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
    accent_color: str = "#f59f1f"
    atmosphere: str = "atelier"
    tagline: str = "Studio"
    tool_groups: tuple[dict[str, Any], ...] = field(default_factory=tuple)


# ----------------------------------------------------------------------------
# Photoshop-Style Grouped Tool Definitions (Reusable across modes)
# ----------------------------------------------------------------------------
GRP_VEC_SELECT = {"id": "grp_vec_select", "label": "Select", "tools": ["vec_select", "vec_node"]}
GRP_SELECT_MOVE = {"id": "grp_vec_select", "label": "Move & Select", "tools": ["vec_select", "move_layer"]}
GRP_VEC_SELECT_ONLY = {"id": "grp_vec_select", "label": "Select", "tools": ["vec_select"]}
GRP_VEC_NODE = {"id": "grp_vec_node", "label": "Node Editor", "tools": ["vec_node"]}
GRP_MARQUEE = {
    "id": "grp_marquee",
    "label": "Marquee Selection",
    "tools": ["select_rect", "select_ellipse", "select_object"],
}
GRP_LASSO = {
    "id": "grp_lasso",
    "label": "Lasso & Magic Wand",
    "tools": ["select_lasso", "select_polygon", "select_wand", "select_color", "select_brush"],
}
GRP_SELECTION = {
    "id": "grp_selection",
    "label": "Selection",
    "tools": [
        "select_rect",
        "select_lasso",
        "select_wand",
        "select_object",
        "select_color",
        "select_ellipse",
        "select_polygon",
        "select_brush",
    ],
}
GRP_CROP = {"id": "grp_crop", "label": "Crop", "tools": ["crop", "perspective_crop", "straighten"]}
GRP_CROP_PHOTO = {"id": "grp_crop", "label": "Crop", "tools": ["crop", "perspective_crop"]}
GRP_STRAIGHTEN = {"id": "grp_straighten", "label": "Straighten", "tools": ["straighten"]}
GRP_BRUSH = {"id": "grp_brush", "label": "Brush", "tools": ["brush", "pencil", "airbrush"]}
GRP_BRUSH_PHOTO = {"id": "grp_brush", "label": "Brush", "tools": ["brush", "airbrush"]}
GRP_ERASER = {"id": "grp_eraser", "label": "Eraser", "tools": ["eraser", "bg_eraser", "obj_eraser"]}
GRP_RETOUCH = {"id": "grp_retouch", "label": "Retouch", "tools": ["spot_heal", "healing_brush", "clone_stamp"]}
GRP_RETOUCH_PHOTO = {"id": "grp_retouch", "label": "Healing", "tools": ["spot_heal", "healing_brush"]}
GRP_CLONE = {"id": "grp_clone", "label": "Clone Stamp", "tools": ["clone_stamp"]}
GRP_EYEDROPPER = {"id": "grp_eyedropper", "label": "Color Picker", "tools": ["eyedropper"]}
GRP_VECTOR = {"id": "grp_vector", "label": "Vector", "tools": ["vec_pen", "vec_freehand", "vec_node"]}
GRP_VECTOR_PEN = {"id": "grp_vector", "label": "Pen & Path", "tools": ["vec_pen", "vec_freehand"]}
GRP_SHAPES = {
    "id": "grp_shapes",
    "label": "Shapes",
    "tools": ["vec_rect", "vec_rounded_rect", "vec_ellipse", "vec_polygon", "vec_star", "vec_line"],
}
GRP_TEXT = {"id": "grp_text", "label": "Text", "tools": ["vec_text", "vec_vtext", "vec_text_path"]}
GRP_TRACE = {"id": "grp_trace", "label": "Trace", "tools": ["trace_tool"]}
GRP_MEASURE = {"id": "grp_measure", "label": "Measure", "tools": ["measure"]}
GRP_ZOOM = {"id": "grp_zoom", "label": "Zoom", "tools": ["zoom"]}
GRP_HAND = {"id": "grp_hand", "label": "Hand", "tools": ["hand", "rotate_canvas"]}
GRP_NAV = {"id": "grp_nav", "label": "Navigate", "tools": ["zoom", "hand", "rotate_canvas"]}

# Contextual Workspace Quick Actions (execute real workspace tools/commands directly)
ACT_CUTOUT = {"id": "act_cutout", "label": "Remove Background", "tools": ["act:cutout"]}
ACT_ADJUST = {"id": "act_adjust", "label": "Adjustments", "tools": ["act:adjust"]}
ACT_COMPARE = {"id": "act_compare", "label": "Before / After", "tools": ["act:compare"]}
ACT_FILL_STROKE = {"id": "act_fill_stroke", "label": "Fill & Stroke", "tools": ["act:fill_stroke"]}
ACT_TRACE_BW = {"id": "act_trace_bw", "label": "Threshold Trace", "tools": ["act:trace_bw"]}
ACT_TRACE_COLOR = {"id": "act_trace_color", "label": "Color Trace", "tools": ["act:trace_color"]}
ACT_TRACE_CENTER = {"id": "act_trace_center", "label": "Centerline Trace", "tools": ["act:trace_center"]}
ACT_TRACE_PREVIEW = {"id": "act_trace_preview", "label": "Live Trace Preview", "tools": ["act:trace_preview"]}
ACT_LASER_IMPORT = {"id": "act_laser_import", "label": "Import Artwork", "tools": ["act:laser_import"]}
ACT_LASER_OPS = {"id": "act_laser_ops", "label": "Laser Operations", "tools": ["act:laser_ops"]}
ACT_LASER_OPT = {"id": "act_laser_opt", "label": "Optimize Paths", "tools": ["act:laser_opt"]}
ACT_LASER_CHECK = {"id": "act_laser_check", "label": "Check Geometry", "tools": ["act:laser_check"]}
SEP = {"id": "sep", "separator": True}

# Full unified Photoshop-style tool groups (used as default / all-tools reference)
ALL_TOOL_GROUPS: list[dict[str, Any]] = [
    GRP_SELECT_MOVE,
    GRP_MARQUEE,
    GRP_LASSO,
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
    GRP_MEASURE,
    GRP_ZOOM,
    GRP_HAND,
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
        default_tool="hand",
        show_layers_drawer=False,
        show_rulers=False,
        inspector_width=318,
        accent_color="#e6b35a",
        atmosphere="darkroom",
        tagline="Darkroom",
        tool_groups=(
            GRP_CROP_PHOTO,
            GRP_STRAIGHTEN,
            GRP_RETOUCH_PHOTO,
            GRP_CLONE,
            GRP_BRUSH_PHOTO,
            GRP_EYEDROPPER,
            {"id": "sep_p1", "separator": True},
            ACT_ADJUST,
            ACT_COMPARE,
            {"id": "sep_p2", "separator": True},
            GRP_ZOOM,
            GRP_HAND,
        ),
    ),
    WorkspaceMode(
        id="raster",
        label="Raster",
        icon="mode_raster",
        shortcut="Alt+2",
        description="Photoshop-inspired pixel editing, selections, brushes, retouching, masks, layers & cutout.",
        page_kind="canvas",
        inspector_panels=("properties", "cutout", "adjustments"),
        focus_panel="properties",
        default_tool="vec_select",
        show_layers_drawer=True,
        show_rulers=False,
        inspector_width=304,
        accent_color="#8b7bff",
        atmosphere="atelier",
        tagline="Pixel Studio",
        tool_groups=(
            GRP_SELECT_MOVE,
            GRP_MARQUEE,
            GRP_LASSO,
            GRP_CROP,
            {"id": "sep_r1", "separator": True},
            GRP_BRUSH,
            GRP_ERASER,
            GRP_RETOUCH,
            {"id": "sep_r2", "separator": True},
            GRP_VECTOR,
            GRP_SHAPES,
            GRP_TEXT,
            GRP_EYEDROPPER,
            ACT_CUTOUT,
            {"id": "sep_r3", "separator": True},
            GRP_ZOOM,
            GRP_HAND,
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
        accent_color="#38bdf8",
        atmosphere="blueprint",
        tagline="Precision SVG",
        tool_groups=(
            GRP_VEC_SELECT_ONLY,
            GRP_VEC_NODE,
            GRP_VECTOR_PEN,
            GRP_SHAPES,
            GRP_TEXT,
            {"id": "sep_v1", "separator": True},
            ACT_FILL_STROKE,
            GRP_EYEDROPPER,
            GRP_MEASURE,
            GRP_TRACE,
            {"id": "sep_v2", "separator": True},
            GRP_ZOOM,
            GRP_HAND,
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
        accent_color="#10b981",
        atmosphere="matrix",
        tagline="Vector Trace",
        tool_groups=(
            GRP_TRACE,
            GRP_SELECTION,
            GRP_CROP,
            {"id": "sep_t1", "separator": True},
            ACT_TRACE_BW,
            ACT_TRACE_COLOR,
            ACT_TRACE_CENTER,
            ACT_TRACE_PREVIEW,
            {"id": "sep_t2", "separator": True},
            GRP_VEC_SELECT_ONLY,
            GRP_VEC_NODE,
            GRP_ZOOM,
            GRP_HAND,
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
        accent_color="#f59e0b",
        atmosphere="laser_bed",
        tagline="Fabrication",
        tool_groups=(
            GRP_SELECT_MOVE,
            GRP_VEC_NODE,
            GRP_SHAPES,
            GRP_VECTOR_PEN,
            GRP_TEXT,
            {"id": "sep_l1", "separator": True},
            GRP_TRACE,
            GRP_MEASURE,
            ACT_LASER_IMPORT,
            ACT_LASER_OPS,
            ACT_LASER_OPT,
            ACT_LASER_CHECK,
            {"id": "sep_l2", "separator": True},
            GRP_ZOOM,
            GRP_HAND,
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
        accent_color="#f43f5e",
        atmosphere="stage",
        tagline="Motion Stage",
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
        accent_color="#0ea5e9",
        atmosphere="cinema",
        tagline="Cinema Edit",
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
        accent_color="#22c55e",
        atmosphere="studio",
        tagline="Delivery",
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
