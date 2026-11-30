"""Persistent User Preferences, Workspace Personalities & Toolbar Customization."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from PyQt6.QtCore import QObject, pyqtSignal

from lasercraft.core.paths import user_config_dir

# Default flat toolbar order (used by Toolbar Editor & ungrouped mode)
DEFAULT_TOOLBAR_ITEMS: list[str] = [
    "vec_select",
    "vec_node",
    "---",
    "move_layer",
    "select_object",
    "select_rect",
    "select_ellipse",
    "select_lasso",
    "select_polygon",
    "select_wand",
    "select_color",
    "select_brush",
    "---",
    "crop",
    "perspective_crop",
    "straighten",
    "---",
    "brush",
    "pencil",
    "airbrush",
    "eraser",
    "bg_eraser",
    "obj_eraser",
    "spot_heal",
    "healing_brush",
    "clone_stamp",
    "eyedropper",
    "---",
    "vec_pen",
    "vec_freehand",
    "vec_rect",
    "vec_rounded_rect",
    "vec_ellipse",
    "vec_polygon",
    "vec_star",
    "vec_line",
    "vec_text",
    "vec_vtext",
    "vec_text_path",
    "---",
    "trace_tool",
    "measure",
    "zoom",
    "hand",
    "rotate_canvas",
]

# Photoshop-inspired grouped tool slots with expandable flyouts
TOOL_GROUPS: list[dict[str, Any]] = [
    {"id": "grp_vec_select", "label": "Select", "tools": ["vec_select", "vec_node"]},
    {"id": "grp_selection", "label": "Selection", "tools": ["select_rect", "select_ellipse", "select_lasso", "select_polygon", "select_wand", "select_color", "select_object", "select_brush", "move_layer"]},
    {"id": "grp_crop", "label": "Crop", "tools": ["crop", "perspective_crop", "straighten"]},
    {"id": "sep_1", "separator": True},
    {"id": "grp_brush", "label": "Brush", "tools": ["brush", "pencil", "airbrush"]},
    {"id": "grp_eraser", "label": "Eraser", "tools": ["eraser", "bg_eraser", "obj_eraser"]},
    {"id": "grp_retouch", "label": "Retouch", "tools": ["spot_heal", "healing_brush", "clone_stamp"]},
    {"id": "grp_eyedropper", "label": "Color Picker", "tools": ["eyedropper"]},
    {"id": "sep_2", "separator": True},
    {"id": "grp_vector", "label": "Vector", "tools": ["vec_pen", "vec_freehand", "vec_node"]},
    {"id": "grp_shapes", "label": "Shapes", "tools": ["vec_rect", "vec_rounded_rect", "vec_ellipse", "vec_polygon", "vec_star", "vec_line"]},
    {"id": "grp_text", "label": "Text", "tools": ["vec_text", "vec_vtext", "vec_text_path"]},
    {"id": "sep_3", "separator": True},
    {"id": "grp_trace", "label": "Trace", "tools": ["trace_tool"]},
    {"id": "grp_measure", "label": "Measure", "tools": ["measure"]},
    {"id": "grp_nav", "label": "Navigate", "tools": ["zoom", "hand", "rotate_canvas"]},
]

# Clean workspace presets: Minimal, Standard, Advanced, Vector, Laser
WORKSPACE_PRESETS: dict[str, dict[str, Any]] = {
    "minimal": {
        "name": "Minimal",
        "short": "Minimal",
        "description": "Maximum canvas space with hidden panels and distraction-free chrome.",
        "panels": ["properties"],
        "docks": [],
        "focus_top": "properties",
        "focus_bottom": "layers",
        "show_toolbar": True,
        "show_inspector": False,
        "show_layers_drawer": False,
        "show_options": True,
        "show_status": False,
        "show_hud": True,
        "show_rulers": False,
        "inspector_width": 292,
    },
    "standard": {
        "name": "Standard",
        "short": "Standard",
        "description": "Balanced minimalist workspace for everyday raster and vector editing.",
        "panels": ["properties", "adjustments"],
        "docks": ["DockProperties", "DockLayers"],
        "focus_top": "properties",
        "focus_bottom": "layers",
        "show_toolbar": True,
        "show_inspector": True,
        "show_layers_drawer": True,
        "show_options": False,
        "show_status": True,
        "show_hud": True,
        "show_rulers": False,
        "inspector_width": 296,
    },
    "advanced": {
        "name": "Advanced",
        "short": "Advanced",
        "description": "Expanded studio with more panels, rulers, and detailed controls visible.",
        "panels": ["properties", "adjustments", "cutout", "trace"],
        "docks": ["DockProperties", "DockAdjustments", "DockCutout", "DockTrace", "DockLayers", "DockHistory"],
        "focus_top": "properties",
        "focus_bottom": "layers",
        "show_toolbar": True,
        "show_inspector": True,
        "show_layers_drawer": True,
        "show_options": True,
        "show_status": True,
        "show_hud": True,
        "show_rulers": True,
        "inspector_width": 324,
    },
    "vector": {
        "name": "Vector",
        "short": "Vector",
        "description": "Optimized for vector shapes, Bézier paths, alignment, and tracing.",
        "panels": ["properties", "trace"],
        "docks": ["DockProperties", "DockTrace", "DockLayers"],
        "focus_top": "properties",
        "focus_bottom": "layers",
        "show_toolbar": True,
        "show_inspector": True,
        "show_layers_drawer": True,
        "show_options": False,
        "show_status": True,
        "show_hud": True,
        "show_rulers": True,
        "inspector_width": 304,
    },
    "laser": {
        "name": "Laser",
        "short": "Laser",
        "description": "Optimized for engraving prep, vector tracing, path validation, and cutting.",
        "panels": ["laser", "trace", "properties"],
        "docks": ["DockLaser", "DockTrace", "DockProperties", "DockLayers"],
        "focus_top": "laser",
        "focus_bottom": "layers",
        "show_toolbar": True,
        "show_inspector": True,
        "show_layers_drawer": True,
        "show_options": False,
        "show_status": True,
        "show_hud": True,
        "show_rulers": True,
        "inspector_width": 320,
    },
}

# Backwards-compatible aliases for legacy workspace preset keys
WORKSPACE_PRESET_ALIASES: dict[str, str] = {
    "general": "standard",
    "creative": "standard",
    "photo": "standard",
    "compact": "minimal",
}


def resolve_workspace_preset(key: str) -> tuple[str, dict[str, Any]]:
    mapped = WORKSPACE_PRESET_ALIASES.get(key, key)
    if mapped in WORKSPACE_PRESETS:
        return mapped, WORKSPACE_PRESETS[mapped]
    return "standard", WORKSPACE_PRESETS["standard"]


@dataclass
class StudioPreferences:
    """All user-customizable preferences persisted to JSON across launches."""

    # Appearance & Themes
    theme_key: str = "obsidian_studio"  # any theme key or "system"
    system_dark_theme: str = "obsidian_studio"
    system_light_theme: str = "light_canvas"
    ui_density: str = "comfortable"  # compact | comfortable | spacious
    ambient_glow: bool = True
    background_gradients: bool = True
    surface_textures: bool = True
    animated_welcome: bool = True
    window_transparency: int = 0  # 0..30 %

    # Typography
    font_family: str = ""  # empty = default system UI stack
    font_size: int = 12
    font_weight: int = 400

    # Animations & Motion
    animations_enabled: bool = True
    respect_os_reduced_motion: bool = True
    reduced_motion: bool = False
    animation_speed: float = 1.0  # 0.4..2.5
    animation_intensity: str = "subtle"  # off | subtle | expressive
    smooth_canvas_zoom: bool = True
    toast_notifications: bool = True

    # Workspace & Panels
    workspace_preset: str = "standard"
    workspace_mode: str = "raster"
    workspace_mode_layouts: dict[str, dict[str, Any]] = field(default_factory=dict)
    custom_workspaces: dict[str, dict[str, Any]] = field(default_factory=dict)
    photo_presets: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    allow_floating_docks: bool = True
    allow_tabbed_docks: bool = True
    inspector_width: int = 296
    inspector_visible: bool = True
    layers_drawer_height: int = 210
    layers_drawer_collapsed: bool = False
    show_home_tips: bool = False
    favorite_workflows: list[str] = field(default_factory=lambda: ["photo", "raster", "vector", "laser"])

    # Toolbar Customization & Tool Discoverability
    toolbar_items: list[str] = field(default_factory=lambda: list(DEFAULT_TOOLBAR_ITEMS))
    toolbar_display_mode: str = "icons_only"  # icons_only | icons_and_labels
    toolbar_icon_size: int = 17  # 14..28
    toolbar_button_size: int = 32  # 26..48
    grouped_toolbar: bool = True
    tool_group_last_used: dict[str, str] = field(default_factory=dict)
    show_tool_previews: bool = True
    show_recent_tools: bool = True
    favorite_tools: list[str] = field(default_factory=list)
    recent_tools: list[str] = field(default_factory=list)
    workspace_toolbars: dict[str, list[str]] = field(default_factory=dict)
    workspace_hidden_tools: dict[str, list[str]] = field(default_factory=dict)
    custom_shortcuts: dict[str, list[str]] = field(default_factory=dict)

    # Canvas Defaults & Environment
    canvas_backdrop: str = "checker"  # checker | dark | gray | white
    canvas_environment: str = "theme"  # theme | studio_matte | micro_dots | blueprint | vignette | clean
    show_floating_hud: bool = True
    grid_spacing: int = 32
    show_rulers: bool = False
    show_grid: bool = False
    show_guides: bool = True
    show_pixel_grid: bool = True
    snap_to_grid: bool = False
    snap_to_guides: bool = True
    snap_to_objects: bool = True

    # Accessibility
    high_contrast_focus: bool = False
    colorblind_palette: str = "none"  # none | okabe_ito | deuteranopia | tritanopia
    ui_scale_percent: int = 100  # 85..135

    # Performance
    autosave_interval_sec: int = 90
    undo_history_limit: int = 50
    minimal_effects_mode: bool = False

    # General
    check_updates_on_startup: bool = True
    crash_recovery_prompt: bool = True
    default_doc_width: int = 1920
    default_doc_height: int = 1080
    default_doc_dpi: int = 96
    recent_files: list[str] = field(default_factory=list)
    max_recent_files: int = 10

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StudioPreferences":
        defaults = cls()
        if not isinstance(data, dict):
            return defaults
        d = defaults.to_dict()
        for k, default_val in d.items():
            if k not in data:
                continue
            val = data[k]
            if isinstance(default_val, bool):
                d[k] = bool(val)
            elif isinstance(default_val, int):
                try:
                    d[k] = int(val)
                except (TypeError, ValueError):
                    pass
            elif isinstance(default_val, float):
                try:
                    d[k] = float(val)
                except (TypeError, ValueError):
                    pass
            elif isinstance(default_val, str):
                d[k] = str(val)
            elif isinstance(default_val, list) and isinstance(val, list):
                d[k] = [str(x) for x in val]
            elif isinstance(default_val, dict) and isinstance(val, dict):
                d[k] = val
        d["font_size"] = max(9, min(18, d["font_size"]))
        d["font_weight"] = max(300, min(700, d["font_weight"]))
        d["animation_speed"] = max(0.3, min(2.5, d["animation_speed"]))
        d["toolbar_icon_size"] = max(14, min(28, d["toolbar_icon_size"]))
        d["toolbar_button_size"] = max(24, min(52, d["toolbar_button_size"]))
        d["grid_spacing"] = max(4, min(256, d["grid_spacing"]))
        d["window_transparency"] = max(0, min(30, d["window_transparency"]))
        d["ui_scale_percent"] = max(85, min(135, d["ui_scale_percent"]))
        d["autosave_interval_sec"] = max(15, min(600, d["autosave_interval_sec"]))
        d["undo_history_limit"] = max(10, min(200, d["undo_history_limit"]))
        d["inspector_width"] = max(260, min(520, d["inspector_width"]))
        d["layers_drawer_height"] = max(120, min(460, d["layers_drawer_height"]))
        if d["workspace_preset"] in WORKSPACE_PRESET_ALIASES:
            d["workspace_preset"] = WORKSPACE_PRESET_ALIASES[d["workspace_preset"]]
        if not d["toolbar_items"]:
            d["toolbar_items"] = list(DEFAULT_TOOLBAR_ITEMS)
        return cls(**d)


class PreferencesManager(QObject):
    """Loads, validates, saves, and broadcasts studio preferences."""

    changed = pyqtSignal(object)  # StudioPreferences

    def __init__(self) -> None:
        super().__init__()
        self._path = os.path.join(user_config_dir(), "preferences.json")
        self.prefs: StudioPreferences = self._load()

    def _load(self) -> StudioPreferences:
        if os.path.isfile(self._path):
            try:
                with open(self._path, "r", encoding="utf-8") as f:
                    return StudioPreferences.from_dict(json.load(f))
            except Exception:
                pass
        return StudioPreferences()

    def save(self, emit: bool = True) -> None:
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            with open(self._path, "w", encoding="utf-8") as f:
                json.dump(self.prefs.to_dict(), f, indent=2)
        except OSError:
            pass
        if emit:
            self.changed.emit(self.prefs)

    def reset_defaults(self) -> StudioPreferences:
        self.prefs = StudioPreferences()
        self.save(emit=True)
        return self.prefs

    def add_recent_file(self, path: str) -> None:
        norm = os.path.abspath(path)
        rec = [p for p in self.prefs.recent_files if os.path.abspath(p) != norm]
        rec.insert(0, norm)
        self.prefs.recent_files = rec[: self.prefs.max_recent_files]
        self.save(emit=False)

    def save_custom_workspace(
        self,
        name: str,
        geometry_b64: str,
        state_b64: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        entry = {"name": name, "geometry": geometry_b64, "state": state_b64}
        if extra:
            entry.update(extra)
        self.prefs.custom_workspaces[name] = entry
        self.save(emit=True)

    def delete_custom_workspace(self, name: str) -> None:
        if name in self.prefs.custom_workspaces:
            self.prefs.custom_workspaces.pop(name, None)
            self.save(emit=True)


_prefs_mgr: PreferencesManager | None = None


def manager() -> PreferencesManager:
    global _prefs_mgr
    if _prefs_mgr is None:
        _prefs_mgr = PreferencesManager()
    return _prefs_mgr


def current() -> StudioPreferences:
    return manager().prefs
