"""Comprehensive 10-Section Preferences Dialog V2 with Live Studio Sync."""

from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import QSize, QTimer
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFontComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import animations, icons, preferences, theme
from .widgets.common import (
    SegmentedControl,
    SliderRow,
    button,
    combo,
    form_row,
    hbox,
    hint,
    section_title,
    separator,
    switch_row,
)


class StudioPreferencesDialog(QDialog):
    """Organized 10-category personalization & preferences center."""

    def __init__(
        self,
        *,
        on_apply: Callable[[], None] | None = None,
        on_open_theme_studio: Callable[[], None] | None = None,
        on_open_toolbar_editor: Callable[[], None] | None = None,
        on_apply_workspace_preset: Callable[[str], None] | None = None,
        on_save_custom_workspace: Callable[[str], None] | None = None,
        on_restore_default_layout: Callable[[], None] | None = None,
        initial_section: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences — LaserCraft Studio")
        self.resize(900, 630)
        self.setMinimumSize(740, 500)

        self._on_apply = on_apply
        self._on_open_theme_studio = on_open_theme_studio
        self._on_open_toolbar_editor = on_open_toolbar_editor
        self._on_apply_workspace_preset = on_apply_workspace_preset
        self._on_save_custom_workspace = on_save_custom_workspace
        self._on_restore_default_layout = on_restore_default_layout
        self._syncing = False
        self._pending_apply = False

        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(40)
        self._apply_timer.timeout.connect(self._flush_debounced_pref)

        self._build_ui()
        self._load_values()
        self.nav.setCurrentRow(max(0, min(initial_section, self.nav.count() - 1)))
        animations.animate_dialog_open(self)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.nav = QListWidget()
        self.nav.setObjectName("NavRail")
        self.nav.setFixedWidth(196)
        self.nav.setIconSize(QSize(16, 16))
        sections = [
            ("Appearance", "sparkle"),
            ("Themes", "palette"),
            ("Typography", "typography"),
            ("Animations", "motion"),
            ("Workspace", "layout"),
            ("Toolbar", "toolbar"),
            ("Canvas", "grid"),
            ("Accessibility", "accessibility"),
            ("Performance", "gauge"),
            ("General", "settings"),
        ]
        for label, ic in sections:
            self.nav.addItem(QListWidgetItem(icons.icon(ic), label))
        body.addWidget(self.nav)

        self.stack = animations.AnimatedStackedWidget()
        self.stack.addWidget(self._page_appearance())
        self.stack.addWidget(self._page_themes())
        self.stack.addWidget(self._page_typography())
        self.stack.addWidget(self._page_animations())
        self.stack.addWidget(self._page_workspace())
        self.stack.addWidget(self._page_toolbar())
        self.stack.addWidget(self._page_canvas())
        self.stack.addWidget(self._page_accessibility())
        self.stack.addWidget(self._page_performance())
        self.stack.addWidget(self._page_general())
        body.addWidget(self.stack, 1)

        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        root.addLayout(body, 1)

        footer = QWidget()
        footer.setObjectName("DialogFooter")
        flay = QHBoxLayout(footer)
        flay.setContentsMargins(16, 10, 16, 10)
        flay.addWidget(button("Reset All to Defaults", "reset", self._reset_all, danger=True))
        flay.addStretch(1)
        flay.addWidget(button("Done", "check", self.accept, primary=True))
        root.addWidget(footer)

    @staticmethod
    def _wrap_page(title: str, subtitle: str) -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setObjectName("PanelScroll")
        scroll.setWidgetResizable(True)
        inner = QWidget()
        inner.setObjectName("Panel")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(24, 18, 24, 24)
        lay.setSpacing(12)
        t = QLabel(title)
        t.setObjectName("PageTitle")
        lay.addWidget(t)
        lay.addWidget(hint(subtitle))
        lay.addWidget(separator())
        scroll.setWidget(inner)
        return scroll, lay

    def _page_appearance(self) -> QWidget:
        page, lay = self._wrap_page("Appearance", "Personalize the studio's visual atmosphere, density, and surface lighting.")

        promo = QHBoxLayout()
        pt = QVBoxLayout()
        pt.setSpacing(2)
        h = QLabel("Theme Studio & Component Mixer")
        h.setObjectName("SubHeading")
        pt.addWidget(h)
        pt.addWidget(hint("Craft custom palettes, mix components from any two themes, and adjust panel/canvas styles live."))
        promo.addLayout(pt, 1)
        promo.addWidget(button("Open Theme Studio", "palette", self._open_theme_studio, primary=True))
        lay.addLayout(promo)
        lay.addWidget(separator())

        lay.addWidget(section_title("Interface Density"))
        self.seg_density = SegmentedControl([("Compact", "compact"), ("Comfortable", "comfortable"), ("Spacious", "spacious")], "comfortable")
        self.seg_density.valueChanged.connect(lambda v: self._set_pref("ui_density", v))
        lay.addWidget(self.seg_density)

        lay.addWidget(section_title("Atmospheric Effects"))
        w1, self.sw_glow = switch_row("Ambient Accent Lighting", True, lambda v: self._set_pref("ambient_glow", v), "Subtle accent glow in the header bar and Home Hero.")
        w2, self.sw_grad = switch_row("Accent Gradients", True, lambda v: self._set_pref("background_gradients", v), "Allow gradient accents on themes that define gradient stops.")
        w3, self.sw_tex = switch_row("Canvas Surround Texture", True, lambda v: self._set_pref("surface_textures", v), "Subtle micro-dots, blueprint grid, or vignette around the artboard.")
        w4, self.sw_welc = switch_row("Animated Studio Effects", True, lambda v: self._set_pref("animated_welcome", v))
        for w in (w1, w2, w3, w4):
            lay.addWidget(w)

        self.sl_trans = SliderRow("Window Transparency", 0, 25, 0, suffix="%", show_reset=True)
        self.sl_trans.valueChanged.connect(lambda v: self._set_pref_debounced("window_transparency", int(v)))
        lay.addWidget(self.sl_trans)
        lay.addStretch(1)
        return page

    def _page_themes(self) -> QWidget:
        page, lay = self._wrap_page("Themes", "Choose from 18 distinct studio themes, automatic system sync, or import .lctheme.json files.")

        self.cmb_theme = combo(self._theme_choices(), "midnight_studio", lambda v: self._set_pref("theme_key", v))
        lay.addLayout(form_row("Active Theme", self.cmb_theme, 130))

        self.cmb_sys_dark = combo([(t.name, t.key) for t in theme.manager().all_themes() if t.dark], "midnight_studio", lambda v: self._set_pref("system_dark_theme", v))
        self.cmb_sys_light = combo([(t.name, t.key) for t in theme.manager().all_themes() if not t.dark], "alabaster_atelier", lambda v: self._set_pref("system_light_theme", v))
        lay.addLayout(form_row("System Dark Pair", self.cmb_sys_dark, 130))
        lay.addLayout(form_row("System Light Pair", self.cmb_sys_light, 130))

        row = QHBoxLayout()
        row.addWidget(button("Open Theme Studio...", "palette", self._open_theme_studio, primary=True))
        row.addWidget(button("Random Theme", "dice", self._quick_random_theme))
        row.addWidget(button("Import Theme...", "import", self._import_theme))
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)
        return page

    def _page_typography(self) -> QWidget:
        page, lay = self._wrap_page("Typography", "Customize interface font family, base size, and weight across the studio.")

        self.font_combo = QFontComboBox()
        self.font_combo.currentFontChanged.connect(lambda f: self._set_pref("font_family", f.family()))
        lay.addLayout(hbox(QLabel("UI Font Family:"), self.font_combo, button("System UI", "reset", lambda: self._set_pref("font_family", ""), tertiary=True)))

        self.sl_font = SliderRow("Base Font Size", 9, 17, 12, suffix=" px", show_reset=True)
        self.sl_font.valueChanged.connect(lambda v: self._set_pref_debounced("font_size", int(v)))
        lay.addWidget(self.sl_font)

        self.cmb_weight = combo(
            [("Light (300)", 300), ("Regular (400)", 400), ("Medium (500)", 500), ("Semibold (600)", 600)],
            400,
            lambda v: self._set_pref("font_weight", int(v)),
        )
        lay.addLayout(form_row("Font Weight", self.cmb_weight, 130))

        lay.addWidget(separator())
        lay.addWidget(section_title("Type Hierarchy Preview"))
        t1 = QLabel("LaserCraft Studio")
        t1.setObjectName("AppTitle")
        t2 = QLabel("SECTION HEADING")
        t2.setObjectName("SectionTitle")
        t3 = QLabel("Body text — smooth Bézier curves, precision laser cut validation, and non-destructive adjustments.")
        t3.setWordWrap(True)
        t4 = hint("Secondary helper caption · Keyboard shortcut metadata")
        t5 = QLabel("X: 1024  Y: 768   RGBA(124, 92, 255, 255)   142.5 mm")
        t5.setObjectName("NumericValue")
        for w in (t1, t2, t3, t4, t5):
            lay.addWidget(w)
        lay.addStretch(1)
        return page

    def _page_animations(self) -> QWidget:
        page, lay = self._wrap_page("Animations & Motion", "Fine-tune transitions, micro-interactions, and accessibility motion controls.")

        w1, self.sw_anim = switch_row("Enable UI Animations", True, lambda v: self._set_pref("animations_enabled", v), "Smooth theme crossfades, gliding rail indicators & collapsible sections.")
        w2, self.sw_os_rm = switch_row("Respect OS Reduced-Motion Setting", True, lambda v: self._set_pref("respect_os_reduced_motion", v))
        w3, self.sw_rm = switch_row("Force Reduced Motion", False, lambda v: self._set_pref("reduced_motion", v))
        w4, self.sw_zoom = switch_row("Smooth Canvas Zooming", True, lambda v: self._set_pref("smooth_canvas_zoom", v))
        w5, self.sw_toast = switch_row("Floating Toast Notifications", True, lambda v: self._set_pref("toast_notifications", v))
        for w in (w1, w2, w3, w4, w5):
            lay.addWidget(w)

        self.sl_speed = SliderRow("Animation Speed", 0.4, 2.5, 1.0, decimals=1, suffix="×", show_reset=True)
        self.sl_speed.valueChanged.connect(lambda v: self._set_pref_debounced("animation_speed", float(v)))
        lay.addWidget(self.sl_speed)

        lay.addWidget(section_title("Motion Style"))
        self.seg_intensity = SegmentedControl([("Off", "off"), ("Subtle", "subtle"), ("Expressive", "expressive")], "subtle")
        self.seg_intensity.valueChanged.connect(lambda v: self._set_pref("animation_intensity", v))
        lay.addWidget(self.seg_intensity)
        lay.addStretch(1)
        return page

    def _page_workspace(self) -> QWidget:
        page, lay = self._wrap_page("Workspace Personalities", "Switch between curated studio layouts or save your own custom arrangement.")

        self.cmb_ws_preset = combo([(v["name"], k) for k, v in preferences.WORKSPACE_PRESETS.items()], "creative", self._apply_ws_preset)
        lay.addLayout(form_row("Active Personality", self.cmb_ws_preset, 140))

        row = QHBoxLayout()
        row.addWidget(button("Save Current Layout...", "save", self._save_custom_ws, primary=True))
        row.addWidget(button("Restore Default", "reset", self._restore_default_ws))
        row.addStretch(1)
        lay.addLayout(row)

        lay.addWidget(section_title("Saved Custom Workspaces"))
        self.list_ws = QListWidget()
        self.list_ws.setObjectName("BorderedList")
        self.list_ws.setMaximumHeight(130)
        lay.addWidget(self.list_ws)
        ws_btns = QHBoxLayout()
        ws_btns.addWidget(button("Apply Selected", "check", self._apply_selected_custom_ws))
        ws_btns.addWidget(button("Delete Selected", "trash", self._delete_selected_custom_ws, danger=True))
        ws_btns.addStretch(1)
        lay.addLayout(ws_btns)

        lay.addWidget(separator())
        w1, self.sw_float = switch_row("Allow Floating Panels", True, lambda v: self._set_pref("allow_floating_docks", v))
        w2, self.sw_tab = switch_row("Allow Tabbed Panels", True, lambda v: self._set_pref("allow_tabbed_docks", v))
        lay.addWidget(w1)
        lay.addWidget(w2)
        lay.addStretch(1)
        return page

    def _page_toolbar(self) -> QWidget:
        page, lay = self._wrap_page("Toolbar", "Tailor tool grouping, icon sizing, and label visibility on the left tool rail.")

        w_grp, self.sw_grouped = switch_row("Compact Grouped Tool Flyouts", True, lambda v: self._set_pref("grouped_toolbar", v), "Group related tools (Shapes, Selections, Paths) so the rail never overflows.")
        lay.addWidget(w_grp)

        lay.addWidget(section_title("Display Mode"))
        self.seg_tb_mode = SegmentedControl([("Icons Only", "icons_only"), ("Icons & Labels", "icons_and_labels")], "icons_only")
        self.seg_tb_mode.valueChanged.connect(lambda v: self._set_pref("toolbar_display_mode", v))
        lay.addWidget(self.seg_tb_mode)

        self.sl_tb_icon = SliderRow("Toolbar Icon Size", 14, 28, 18, suffix=" px", show_reset=True)
        self.sl_tb_icon.valueChanged.connect(lambda v: self._set_pref_debounced("toolbar_icon_size", int(v)))
        self.sl_tb_btn = SliderRow("Toolbar Button Size", 26, 48, 34, suffix=" px", show_reset=True)
        self.sl_tb_btn.valueChanged.connect(lambda v: self._set_pref_debounced("toolbar_button_size", int(v)))
        lay.addWidget(self.sl_tb_icon)
        lay.addWidget(self.sl_tb_btn)

        row = QHBoxLayout()
        row.addWidget(button("Open Visual Toolbar Editor...", "toolbar", self._open_toolbar_editor, primary=True))
        row.addWidget(button("Reset Toolbar", "reset", self._reset_toolbar))
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)
        return page

    def _page_canvas(self) -> QWidget:
        page, lay = self._wrap_page("Canvas Environment", "Configure artboard backdrop, surround atmosphere, floating HUD, rulers & snapping.")

        self.cmb_env = combo(
            [
                ("Match Active Theme", "theme"),
                ("Studio Matte", "studio_matte"),
                ("Optical Micro-Dots", "micro_dots"),
                ("Blueprint Grid", "blueprint"),
                ("Darkroom Vignette", "vignette"),
                ("Pure Flat Clean", "clean"),
            ],
            "theme",
            lambda v: self._set_pref("canvas_environment", v),
        )
        lay.addLayout(form_row("Canvas Surround", self.cmb_env, 140))

        self.cmb_backdrop = combo(
            [("Transparency Checkerboard", "checker"), ("Dark Matte", "dark"), ("Neutral Gray", "gray"), ("Pure White", "white")],
            "checker",
            lambda v: self._set_pref("canvas_backdrop", v),
        )
        lay.addLayout(form_row("Artboard Backdrop", self.cmb_backdrop, 140))

        self.sp_grid = QSpinBox()
        self.sp_grid.setRange(4, 256)
        self.sp_grid.setSuffix(" px")
        self.sp_grid.valueChanged.connect(lambda v: self._set_pref("grid_spacing", int(v)))
        lay.addLayout(form_row("Grid Spacing", self.sp_grid, 140))

        w0, self.sw_hud = switch_row("Show Floating Canvas HUD", True, lambda v: self._set_pref("show_floating_hud", v), "Compact floating zoom, grid, guides & backdrop controls on canvas.")
        w1, self.sw_rulers = switch_row("Show Rulers", True, lambda v: self._set_pref("show_rulers", v))
        w2, self.sw_grid = switch_row("Show Grid", False, lambda v: self._set_pref("show_grid", v))
        w3, self.sw_guides = switch_row("Show Guides", True, lambda v: self._set_pref("show_guides", v))
        w4, self.sw_pgrid = switch_row("Auto Pixel Grid (≥ 800% Zoom)", True, lambda v: self._set_pref("show_pixel_grid", v))
        w5, self.sw_sgrid = switch_row("Snap to Grid", False, lambda v: self._set_pref("snap_to_grid", v))
        w6, self.sw_sobj = switch_row("Snap to Objects & Artboard", True, lambda v: self._set_pref("snap_to_objects", v))
        for w in (w0, w1, w2, w3, w4, w5, w6):
            lay.addWidget(w)
        lay.addStretch(1)
        return page

    def _page_accessibility(self) -> QWidget:
        page, lay = self._wrap_page("Accessibility", "Ensure strong focus outlines, comfortable UI scale, and colorblind-safe options.")

        w1, self.sw_focus = switch_row("High-Visibility Focus Indicators", False, lambda v: self._set_pref("high_contrast_focus", v))
        lay.addWidget(w1)

        self.sl_scale = SliderRow("UI Text Scale", 85, 135, 100, suffix="%", show_reset=True)
        self.sl_scale.valueChanged.connect(lambda v: self._set_pref_debounced("ui_scale_percent", int(v)))
        lay.addWidget(self.sl_scale)

        self.cmb_cb = combo([("Standard Theme Palette", "none"), ("High Contrast Okabe-Ito (Colorblind-Safe)", "okabe_ito")], "none", self._on_cb_changed)
        lay.addLayout(form_row("Colorblind Palette", self.cmb_cb, 145))
        lay.addWidget(button("Activate High Contrast Accessible Theme", "accessibility", lambda: self._set_pref("theme_key", "high_contrast")))
        lay.addStretch(1)
        return page

    def _page_performance(self) -> QWidget:
        page, lay = self._wrap_page("Performance", "Tune autosave intervals, undo history memory, and low-overhead rendering.")

        w1, self.sw_min_fx = switch_row("Minimal Effects Mode (Max Performance)", False, lambda v: self._set_pref("minimal_effects_mode", v), "Disables shadows, ambient glow, pasteboard textures, and transitions.")
        lay.addWidget(w1)

        self.sp_autosave = QSpinBox()
        self.sp_autosave.setRange(15, 600)
        self.sp_autosave.setSuffix(" sec")
        self.sp_autosave.valueChanged.connect(lambda v: self._set_pref("autosave_interval_sec", int(v)))
        lay.addLayout(form_row("Autosave Interval", self.sp_autosave, 145))

        self.sp_undo = QSpinBox()
        self.sp_undo.setRange(10, 200)
        self.sp_undo.setSuffix(" steps")
        self.sp_undo.valueChanged.connect(lambda v: self._set_pref("undo_history_limit", int(v)))
        lay.addLayout(form_row("Undo Stack Limit", self.sp_undo, 145))
        lay.addStretch(1)
        return page

    def _page_general(self) -> QWidget:
        page, lay = self._wrap_page("General", "Startup behavior, Home tips, crash recovery, and default new canvas size.")

        w0, self.sw_tips = switch_row("Show Quick Shortcuts on Home Screen", True, lambda v: self._set_pref("show_home_tips", v))
        w1, self.sw_upd = switch_row("Check for Updates Automatically", True, lambda v: self._set_pref("check_updates_on_startup", v))
        w2, self.sw_rec = switch_row("Prompt for Crash Recovery Files", True, lambda v: self._set_pref("crash_recovery_prompt", v))
        for w in (w0, w1, w2):
            lay.addWidget(w)

        lay.addWidget(section_title("Default New Document"))
        self.sp_dw = QSpinBox()
        self.sp_dw.setRange(64, 16384)
        self.sp_dw.setSuffix(" px")
        self.sp_dw.valueChanged.connect(lambda v: self._set_pref("default_doc_width", int(v)))
        self.sp_dh = QSpinBox()
        self.sp_dh.setRange(64, 16384)
        self.sp_dh.setSuffix(" px")
        self.sp_dh.valueChanged.connect(lambda v: self._set_pref("default_doc_height", int(v)))
        self.sp_ddpi = QSpinBox()
        self.sp_ddpi.setRange(72, 1200)
        self.sp_ddpi.setSuffix(" DPI")
        self.sp_ddpi.valueChanged.connect(lambda v: self._set_pref("default_doc_dpi", int(v)))
        lay.addLayout(form_row("Default Width", self.sp_dw, 140))
        lay.addLayout(form_row("Default Height", self.sp_dh, 140))
        lay.addLayout(form_row("Default DPI", self.sp_ddpi, 140))

        lay.addWidget(separator())
        lay.addWidget(button("Clear Recent Files List", "trash", self._clear_recent))
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------------
    def _theme_choices(self) -> list[tuple[str, str]]:
        choices = [("Automatic (Follow OS System Theme)", "system")]
        for spec in theme.manager().all_themes():
            suffix = " (Custom)" if not spec.builtin else ""
            choices.append((f"{spec.name}{suffix}", spec.key))
        return choices

    def _reload_theme_combos(self) -> None:
        self._syncing = True
        p = preferences.current()
        all_specs = theme.manager().all_themes()

        self.cmb_theme.clear()
        for label, key in self._theme_choices():
            self.cmb_theme.addItem(label, key)
        self._set_combo(self.cmb_theme, p.theme_key)

        self.cmb_sys_dark.clear()
        for t in all_specs:
            if t.dark:
                self.cmb_sys_dark.addItem(t.name, t.key)
        self._set_combo(self.cmb_sys_dark, p.system_dark_theme)

        self.cmb_sys_light.clear()
        for t in all_specs:
            if not t.dark:
                self.cmb_sys_light.addItem(t.name, t.key)
        self._set_combo(self.cmb_sys_light, p.system_light_theme)
        self._syncing = False

    def _load_values(self) -> None:
        self._syncing = True
        p = preferences.current()
        self.seg_density.setValue(p.ui_density)
        self.sw_glow.setChecked(p.ambient_glow)
        self.sw_grad.setChecked(p.background_gradients)
        self.sw_tex.setChecked(p.surface_textures)
        self.sw_welc.setChecked(p.animated_welcome)
        self.sl_trans.setValue(p.window_transparency)

        self._set_combo(self.cmb_theme, p.theme_key)
        self._set_combo(self.cmb_sys_dark, p.system_dark_theme)
        self._set_combo(self.cmb_sys_light, p.system_light_theme)

        if p.font_family:
            self.font_combo.setCurrentFont(QFont(p.font_family))
        self.sl_font.setValue(p.font_size)
        self._set_combo(self.cmb_weight, p.font_weight)

        self.sw_anim.setChecked(p.animations_enabled)
        self.sw_os_rm.setChecked(p.respect_os_reduced_motion)
        self.sw_rm.setChecked(p.reduced_motion)
        self.sw_zoom.setChecked(p.smooth_canvas_zoom)
        self.sw_toast.setChecked(p.toast_notifications)
        self.sl_speed.setValue(p.animation_speed)
        self.seg_intensity.setValue(p.animation_intensity)

        resolved_ws, _ = preferences.resolve_workspace_preset(p.workspace_preset)
        self._set_combo(self.cmb_ws_preset, resolved_ws)
        self._refresh_custom_ws_list()
        self.sw_float.setChecked(p.allow_floating_docks)
        self.sw_tab.setChecked(p.allow_tabbed_docks)

        self.sw_grouped.setChecked(p.grouped_toolbar)
        self.seg_tb_mode.setValue(p.toolbar_display_mode)
        self.sl_tb_icon.setValue(p.toolbar_icon_size)
        self.sl_tb_btn.setValue(p.toolbar_button_size)

        self._set_combo(self.cmb_env, p.canvas_environment)
        self._set_combo(self.cmb_backdrop, p.canvas_backdrop)
        self.sp_grid.setValue(p.grid_spacing)
        self.sw_hud.setChecked(p.show_floating_hud)
        self.sw_rulers.setChecked(p.show_rulers)
        self.sw_grid.setChecked(p.show_grid)
        self.sw_guides.setChecked(p.show_guides)
        self.sw_pgrid.setChecked(p.show_pixel_grid)
        self.sw_sgrid.setChecked(p.snap_to_grid)
        self.sw_sobj.setChecked(p.snap_to_objects)

        self.sw_focus.setChecked(p.high_contrast_focus)
        self.sl_scale.setValue(p.ui_scale_percent)
        self._set_combo(self.cmb_cb, p.colorblind_palette)

        self.sw_min_fx.setChecked(p.minimal_effects_mode)
        self.sp_autosave.setValue(p.autosave_interval_sec)
        self.sp_undo.setValue(p.undo_history_limit)

        self.sw_tips.setChecked(p.show_home_tips)
        self.sw_upd.setChecked(p.check_updates_on_startup)
        self.sw_rec.setChecked(p.crash_recovery_prompt)
        self.sp_dw.setValue(p.default_doc_width)
        self.sp_dh.setValue(p.default_doc_height)
        self.sp_ddpi.setValue(p.default_doc_dpi)
        self._syncing = False

    @staticmethod
    def _set_combo(cmb, val) -> None:
        idx = cmb.findData(val)
        if idx >= 0:
            cmb.setCurrentIndex(idx)

    def _refresh_self_theme(self) -> None:
        self.setPalette(theme.build_qpalette(theme.current()))
        self.setStyleSheet(theme.build_stylesheet(theme.current(), high_contrast_focus=preferences.current().high_contrast_focus))

    def _set_pref(self, key: str, value) -> None:
        if self._syncing:
            return
        self._apply_timer.stop()
        self._pending_apply = False
        setattr(preferences.current(), key, value)
        preferences.manager().save(emit=True)
        if self._on_apply:
            self._on_apply()
        self._refresh_self_theme()

    def _set_pref_debounced(self, key: str, value) -> None:
        if self._syncing:
            return
        setattr(preferences.current(), key, value)
        self._pending_apply = True
        self._apply_timer.start()

    def _flush_debounced_pref(self) -> None:
        if not self._pending_apply:
            return
        self._pending_apply = False
        preferences.manager().save(emit=True)
        if self._on_apply:
            self._on_apply()
        self._refresh_self_theme()

    def accept(self) -> None:
        if self._apply_timer.isActive():
            self._apply_timer.stop()
        self._flush_debounced_pref()
        super().accept()

    def reject(self) -> None:
        if self._apply_timer.isActive():
            self._apply_timer.stop()
        self._flush_debounced_pref()
        super().reject()

    def _open_theme_studio(self) -> None:
        if self._on_open_theme_studio:
            self._on_open_theme_studio()
            self._reload_theme_combos()
            self._load_values()

    def _open_toolbar_editor(self) -> None:
        if self._on_open_toolbar_editor:
            self._on_open_toolbar_editor()
            self._load_values()

    def _quick_random_theme(self) -> None:
        spec = theme.generate_random_theme()
        saved = theme.manager().save_custom_theme(spec)
        self._reload_theme_combos()
        self._set_pref("theme_key", saved.key)
        self._load_values()

    def _import_theme(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Theme", "", "Theme JSON (*.lctheme.json *.json)")
        if not path:
            return
        try:
            imp = theme.manager().import_theme(path)
            self._reload_theme_combos()
            self._set_pref("theme_key", imp.key)
            self._load_values()
        except Exception as exc:
            QMessageBox.critical(self, "Import Failed", str(exc))

    def _apply_ws_preset(self, key: str) -> None:
        if self._syncing:
            return
        self._set_pref("workspace_preset", key)
        if self._on_apply_workspace_preset:
            self._on_apply_workspace_preset(key)

    def _save_custom_ws(self) -> None:
        name, ok = QInputDialog.getText(self, "Save Workspace Layout", "Workspace Name:")
        if ok and name.strip() and self._on_save_custom_workspace:
            self._on_save_custom_workspace(name.strip())
            self._refresh_custom_ws_list()

    def _restore_default_ws(self) -> None:
        if self._on_restore_default_layout:
            self._on_restore_default_layout()

    def _refresh_custom_ws_list(self) -> None:
        self.list_ws.clear()
        for name in sorted(preferences.current().custom_workspaces.keys()):
            self.list_ws.addItem(name)

    def _apply_selected_custom_ws(self) -> None:
        it = self.list_ws.currentItem()
        if it and self._on_apply_workspace_preset:
            self._on_apply_workspace_preset(f"custom:{it.text()}")

    def _delete_selected_custom_ws(self) -> None:
        it = self.list_ws.currentItem()
        if it:
            preferences.manager().delete_custom_workspace(it.text())
            self._refresh_custom_ws_list()

    def _reset_toolbar(self) -> None:
        p = preferences.current()
        p.toolbar_items = list(preferences.DEFAULT_TOOLBAR_ITEMS)
        p.toolbar_display_mode = "icons_only"
        p.toolbar_icon_size = 18
        p.toolbar_button_size = 34
        p.grouped_toolbar = True
        preferences.manager().save(emit=True)
        self._load_values()
        if self._on_apply:
            self._on_apply()

    def _on_cb_changed(self, val: str) -> None:
        if self._syncing:
            return
        p = preferences.current()
        p.colorblind_palette = val
        if val == "okabe_ito":
            p.theme_key = "high_contrast"
        preferences.manager().save(emit=True)
        if self._on_apply:
            self._on_apply()
        self._refresh_self_theme()
        self._load_values()

    def _clear_recent(self) -> None:
        preferences.current().recent_files.clear()
        preferences.manager().save(emit=True)
        if self._on_apply:
            self._on_apply()

    def _reset_all(self) -> None:
        res = QMessageBox.question(
            self,
            "Reset Preferences",
            "Reset all preferences to LaserCraft Studio defaults?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if res == QMessageBox.StandardButton.Yes:
            self._apply_timer.stop()
            self._pending_apply = False
            preferences.manager().reset_defaults()
            self._reload_theme_combos()
            self._load_values()
            if self._on_apply:
                self._on_apply()
            self._refresh_self_theme()
