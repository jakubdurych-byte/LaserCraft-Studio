"""Declarative registry of LaserCraft Studio's 8 Creative Suite Workspace Modes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class WorkspaceMode:
    """Definition of one top-level creative mode in the suite."""

    id: str
    label: str
    icon: str
    shortcut: str
    description: str
    page_kind: str  # "canvas" | "motion" | "video" | "export"
    inspector_panels: tuple[str, ...] = ("properties",)
    focus_panel: str = "properties"
    default_tool: str = "vec_select"
    show_layers_drawer: bool = True
    show_rulers: bool = False
    inspector_width: int = 304
    tool_groups: tuple[dict[str, Any], ...] = field(default_factory=tuple)


# ----------------------------------------------------------------------------
# Photoshop-Style Grouped Tool Definitions (Reusable across modes)
# ----------------------------------------------------------------------------
GRP_VEC_SELECT = {"id": "grp_vec_select", "label": "Select", "tools": ["vec_select", "vec_node"]}
GRP_SELECTION = {
    "id": "grp_selection",
    "label": "Selection",
    "tools": [
        "move_layer",
        "select_object",
        "select_rect",
        "select_ellipse",
        "select_lasso",
        "select_polygon",
        "select_wand",
        "select_color",
        "select_brush",
    ],
}
GRP_CROP = {"id": "grp_crop", "label": "Crop", "tools": ["crop", "perspective_crop", "straighten"]}
GRP_BRUSH = {"id": "grp_brush", "label": "Brush", "tools": ["brush", "pencil", "airbrush"]}
GRP_ERASER = {"id": "grp_eraser", "label": "Eraser", "tools": ["eraser", "bg_eraser", "obj_eraser"]}
GRP_RETOUCH = {"id": "grp_retouch", "label": "Retouch", "tools": ["spot_heal", "healing_brush", "clone_stamp"]}
GRP_EYEDROPPER = {"id": "grp_eyedropper", "label": "Color Picker", "tools": ["eyedropper"]}
GRP_VECTOR = {"id": "grp_vector", "label": "Vector", "tools": ["vec_pen", "vec_freehand", "vec_node"]}
GRP_SHAPES = {
    "id": "grp_shapes",
    "label": "Shapes",
    "tools": ["vec_rect", "vec_rounded_rect", "vec_ellipse", "vec_polygon", "vec_star", "vec_line"],
}
GRP_TEXT = {"id": "grp_text", "label": "Text", "tools": ["vec_text", "vec_vtext", "vec_text_path"]}
GRP_TRACE = {"id": "grp_trace", "label": "Trace", "tools": ["trace_tool"]}
GRP_NAV = {"id": "grp_nav", "label": "Navigate", "tools": ["zoom", "hand", "rotate_canvas"]}
SEP = {"id": "sep", "separator": True}

# Full unified Photoshop-style tool groups (used as default / all-tools reference)
ALL_TOOL_GROUPS: list[dict[str, Any]] = [
    GRP_VEC_SELECT,
    GRP_SELECTION,
    GRP_CROP,
    {"id": "sep_1", "separator": True},
    GRP_BRUSH,
    GRP_ERASER,
    GRP_RETOUCH,
    GRP_EYEDROPPER,
    {"id": "sep_2", "separator": True},
    GRP_VECTOR,
    GRP_SHAPES,
    GRP_TEXT,
    {"id": "sep_3", "separator": True},
    GRP_TRACE,
    GRP_NAV,
]


# ----------------------------------------------------------------------------
# The 8 Creative Suite Modes
# ----------------------------------------------------------------------------
WORKSPACE_MODES: list[WorkspaceMode] = [
    WorkspaceMode(
        id="photo",
        label="Photo",
        icon="mode_photo",
        shortcut="Alt+1",
        description="Lightroom-inspired non-destructive photo grading, histogram, presets, lens correction & crop.",
        page_kind="canvas",
        inspector_panels=("photo", "properties"),
        focus_panel="photo",
        default_tool="crop",
        show_layers_drawer=False,
        show_rulers=False,
        inspector_width=318,
        tool_groups=(
            GRP_CROP,
            GRP_RETOUCH,
            GRP_EYEDROPPER,
            {"id": "sep_p1", "separator": True},
            GRP_NAV,
        ),
    ),
    WorkspaceMode(
        id="raster",
        label="Raster",
        icon="mode_raster",
        shortcut="Alt+2",
        description="Photoshop-inspired pixel editing, selections, brushes, retouching, masks, layers & cutout.",
        page_kind="canvas",
        inspector_panels=("properties", "cutout", "adjustments", "enhance"),
        focus_panel="properties",
        default_tool="vec_select",
        show_layers_drawer=True,
        show_rulers=False,
        inspector_width=304,
        tool_groups=(
            GRP_VEC_SELECT,
            GRP_SELECTION,
            GRP_CROP,
            {"id": "sep_r1", "separator": True},
            GRP_BRUSH,
            GRP_ERASER,
            GRP_RETOUCH,
            GRP_EYEDROPPER,
            {"id": "sep_r2", "separator": True},
            GRP_TEXT,
            GRP_NAV,
        ),
    ),
    WorkspaceMode(
        id="vector",
        label="Vector",
        icon="mode_vector",
        shortcut="Alt+3",
        description="Illustrator & Affinity-inspired SVG creation, Bézier paths, nodes, shapes, text & booleans.",
        page_kind="canvas",
        inspector_panels=("properties", "trace"),
        focus_panel="properties",
        default_tool="vec_select",
        show_layers_drawer=True,
        show_rulers=True,
        inspector_width=306,
        tool_groups=(
            GRP_VEC_SELECT,
            GRP_VECTOR,
            GRP_SHAPES,
            GRP_TEXT,
            {"id": "sep_v1", "separator": True},
            GRP_EYEDROPPER,
            GRP_NAV,
        ),
    ),
    WorkspaceMode(
        id="trace",
        label="Trace",
        icon="mode_trace",
        shortcut="Alt+4",
        description="Dedicated bitmap-to-vector tracing studio with live preview, cleanup & editable path output.",
        page_kind="canvas",
        inspector_panels=("trace", "properties"),
        focus_panel="trace",
        default_tool="trace_tool",
        show_layers_drawer=True,
        show_rulers=False,
        inspector_width=312,
        tool_groups=(
            GRP_TRACE,
            GRP_VEC_SELECT,
            GRP_SELECTION,
            GRP_CROP,
            {"id": "sep_t1", "separator": True},
            GRP_NAV,
        ),
    ),
    WorkspaceMode(
        id="laser",
        label="Laser",
        icon="mode_laser",
        shortcut="Alt+5",
        description="Fabrication workshop for Cut / Score / Engrave / Mark operations, materials & path validation.",
        page_kind="canvas",
        inspector_panels=("laser", "trace", "properties"),
        focus_panel="laser",
        default_tool="vec_select",
        show_layers_drawer=True,
        show_rulers=True,
        inspector_width=328,
        tool_groups=(
            GRP_VEC_SELECT,
            GRP_VECTOR,
            GRP_SHAPES,
            GRP_TEXT,
            {"id": "sep_l1", "separator": True},
            GRP_TRACE,
            GRP_NAV,
        ),
    ),
    WorkspaceMode(
        id="motion",
        label="Motion",
        icon="mode_motion",
        shortcut="Alt+6",
        description="After Effects-inspired keyframe animation, timeline, motion paths, easing & animated export.",
        page_kind="motion",
        inspector_panels=("properties",),
        focus_panel="properties",
        default_tool="vec_select",
        show_layers_drawer=True,
        show_rulers=False,
        inspector_width=304,
        tool_groups=(GRP_VEC_SELECT, GRP_SHAPES, GRP_TEXT, GRP_NAV),
    ),
    WorkspaceMode(
        id="video",
        label="Video",
        icon="mode_video",
        shortcut="Alt+7",
        description="DaVinci Resolve-inspired multi-track video timeline, cutting, transitions, color, titles & audio.",
        page_kind="video",
        inspector_panels=("properties",),
        focus_panel="properties",
        default_tool="vec_select",
        show_layers_drawer=False,
        show_rulers=False,
        inspector_width=304,
        tool_groups=(),
    ),
    WorkspaceMode(
        id="export",
        label="Export",
        icon="mode_export",
        shortcut="Alt+8",
        description="Dedicated single-file & batch export and format conversion studio with presets & live preview.",
        page_kind="export",
        inspector_panels=(),
        focus_panel="properties",
        default_tool="vec_select",
        show_layers_drawer=False,
        show_rulers=False,
        inspector_width=304,
        tool_groups=(),
    ),
]

MODE_BY_ID: dict[str, WorkspaceMode] = {m.id: m for m in WORKSPACE_MODES}
MODE_ORDER: list[str] = [m.id for m in WORKSPACE_MODES]

# Legacy workflow IDs preserved for backward compatibility
MODE_ALIASES: dict[str, str] = {
    "design": "raster",
    "edit": "raster",
    "pixel": "raster",
    "convert": "export",
}


def resolve_mode_id(mode_id: str) -> str:
    return MODE_ALIASES.get(mode_id, mode_id)
