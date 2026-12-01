"""Interactive Animated Hover Tool Preview Cards & Rich Tool Metadata Catalog.

Provides beginner-friendly, non-intrusive hover preview popovers featuring:
- Tool icon, name, concise description, keyboard shortcut, and practical tip
- Compact procedural QPainter visual demonstration (30fps lightweight animation)
- Natural hover delay (~520ms), graceful linger when entering card, zero click interference
- Intelligent screen-clamped positioning that avoids obstructing the active canvas
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from . import icons, preferences, theme


@dataclass(frozen=True)
class ToolPreviewSpec:
    id: str
    name: str
    icon: str
    description: str
    shortcut: str = ""
    tip: str = ""
    demo_kind: str = "shape"  # selects lightweight procedural demonstration


# ----------------------------------------------------------------------------
# Complete Beginner-Friendly Tool & Action Preview Catalog
# ----------------------------------------------------------------------------
TOOL_PREVIEWS: dict[str, ToolPreviewSpec] = {
    # --- Selection & Move ---
    "vec_select": ToolPreviewSpec(
        "vec_select", "Select & Transform", "select",
        "Select, move, resize, and rotate vector objects and layers.",
        "V", "Hold Shift to select multiple objects or lock aspect ratio.", "shape",
    ),
    "move_layer": ToolPreviewSpec(
        "move_layer", "Move Layer", "move",
        "Reposition the active raster layer freely across the canvas.",
        "M", "Drag directly on the canvas to nudge or align layers.", "navigate",
    ),
    "select_rect": ToolPreviewSpec(
        "select_rect", "Rectangle Selection", "marquee_rect",
        "Select a rectangular area for editing, masking, or cutout.",
        "R", "Hold Shift to add, Alt to subtract from the current selection.", "select_marquee",
    ),
    "select_ellipse": ToolPreviewSpec(
        "select_ellipse", "Ellipse Selection", "marquee_ellipse",
        "Select circular or oval regions of a raster layer.",
        "", "Hold Shift while dragging to constrain to a perfect circle.", "select_marquee",
    ),
    "select_lasso": ToolPreviewSpec(
        "select_lasso", "Freehand Lasso", "lasso",
        "Draw a custom freehand outline to select irregular areas.",
        "L", "Release the mouse to automatically close the selection loop.", "select_lasso",
    ),
    "select_polygon": ToolPreviewSpec(
        "select_polygon", "Polygon Lasso", "polygon_lasso",
        "Click corner points to trace straight-edged selections.",
        "", "Double-click or press Enter to close the polygon selection.", "select_lasso",
    ),
    "select_wand": ToolPreviewSpec(
        "select_wand", "Magic Wand Selection", "wand",
        "Select areas of similar color automatically with one click.",
        "W", "Adjust Tolerance in Properties to capture more or fewer shades.", "select_wand",
    ),
    "select_color": ToolPreviewSpec(
        "select_color", "Color Range Selection", "color_select",
        "Select all pixels matching a clicked color across the entire layer.",
        "", "Ideal for isolating uniform skies, logos, or flat backgrounds.", "select_wand",
    ),
    "select_object": ToolPreviewSpec(
        "select_object", "Object Selection", "object_select",
        "Drag a box around a subject to detect and isolate it cleanly.",
        "", "Use Cutout panel afterward to refine edges or replace background.", "cutout",
    ),
    "select_brush": ToolPreviewSpec(
        "select_brush", "Selection Brush", "brush",
        "Paint directly over regions to add or subtract from a selection.",
        "", "Adjust brush size in Properties for fine edge touch-ups.", "select_lasso",
    ),
    # --- Crop & Geometry ---
    "crop": ToolPreviewSpec(
        "crop", "Crop", "crop",
        "Remove unwanted areas of an image and adjust its composition.",
        "C", "Drag a crop box using the rule-of-thirds grid, then press Enter.", "crop",
    ),
    "perspective_crop": ToolPreviewSpec(
        "perspective_crop", "Perspective Crop", "perspective",
        "Correct tilted signs, documents, or angled photos into flat rectangles.",
        "", "Drag the four corners onto the subject's edges, then press Enter.", "perspective",
    ),
    "straighten": ToolPreviewSpec(
        "straighten", "Straighten Horizon", "straighten",
        "Level tilted photos and automatically crop away empty corners.",
        "", "Drag a line along any horizon or vertical edge to level it.", "straighten",
    ),
    # --- Brush, Eraser & Retouch ---
    "brush": ToolPreviewSpec(
        "brush", "Paint Brush", "brush",
        "Paint smooth, anti-aliased strokes with customizable size and opacity.",
        "B", "Use Eyedropper (I) to sample colors directly from the canvas.", "brush",
    ),
    "pencil": ToolPreviewSpec(
        "pencil", "Pencil", "pencil",
        "Draw crisp, hard-edged pixel strokes with 100% edge hardness.",
        "", "Great for pixel art, sharp masks, and clean technical sketches.", "brush",
    ),
    "airbrush": ToolPreviewSpec(
        "airbrush", "Airbrush", "airbrush",
        "Build up soft, diffused shading and gentle gradients gradually.",
        "", "Layer multiple light passes for smooth atmospheric shading.", "brush",
    ),
    "eraser": ToolPreviewSpec(
        "eraser", "Eraser", "eraser",
        "Erase pixels back to clean transparency on the active raster layer.",
        "E", "Lower opacity in Properties for gentle partial fading.", "eraser",
    ),
    "bg_eraser": ToolPreviewSpec(
        "bg_eraser", "Background Eraser", "bg_eraser",
        "Sample the background color on press and erase matching pixels.",
        "", "Keep the crosshair on the background color while brushing edges.", "eraser",
    ),
    "obj_eraser": ToolPreviewSpec(
        "obj_eraser", "Object Eraser", "obj_eraser",
        "Paint over unwanted objects to seamlessly remove and reconstruct them.",
        "", "Paint slightly past the object's edge for cleaner fill blending.", "retouch",
    ),
    "spot_heal": ToolPreviewSpec(
        "spot_heal", "Spot Removal", "spot_heal",
        "Click blemishes, dust spots, or sensor marks to heal them instantly.",
        "", "Use a brush size just slightly larger than the spot.", "retouch",
    ),
    "healing_brush": ToolPreviewSpec(
        "healing_brush", "Healing Brush", "healing",
        "Clone texture while seamlessly matching destination lighting and tone.",
        "J", "Hold Alt and click a clean area first to set the texture source.", "retouch",
    ),
    "clone_stamp": ToolPreviewSpec(
        "clone_stamp", "Clone Stamp", "clone_stamp",
        "Duplicate pixels from one area of an image onto another.",
        "S", "Hold Alt and click to set the clone source before painting.", "retouch",
    ),
    "eyedropper": ToolPreviewSpec(
        "eyedropper", "Color Picker (Eyedropper)", "eyedropper",
        "Sample exact colors from anywhere on the canvas.",
        "I", "Click and drag to inspect live pixel colors in real time.", "eyedropper",
    ),
    # --- Vector & Shapes ---
    "vec_node": ToolPreviewSpec(
        "vec_node", "Node Editor", "direct_select",
        "Edit individual path anchor points and Bézier curve handles.",
        "A", "Double-click a path segment to insert a new editable node.", "node",
    ),
    "vec_pen": ToolPreviewSpec(
        "vec_pen", "Pen Tool", "pen",
        "Create precise vector paths using anchor points and Bézier curves.",
        "P", "Click for sharp corners; click and drag to pull smooth curve handles.", "pen",
    ),
    "vec_freehand": ToolPreviewSpec(
        "vec_freehand", "Freehand Vector Path", "freehand",
        "Sketch natural vector strokes that convert into clean smooth curves.",
        "N", "Draw fluidly — paths are automatically simplified on release.", "pen",
    ),
    "vec_rect": ToolPreviewSpec(
        "vec_rect", "Rectangle", "rect",
        "Draw editable vector rectangles and squares with crisp edges.",
        "U", "Hold Shift while dragging to draw a perfect square.", "shape",
    ),
    "vec_rounded_rect": ToolPreviewSpec(
        "vec_rounded_rect", "Rounded Rectangle", "rounded_rect",
        "Draw vector rectangles with smooth customizable corner radii.",
        "", "Adjust corner radius in the options bar or Properties panel.", "shape",
    ),
    "vec_ellipse": ToolPreviewSpec(
        "vec_ellipse", "Ellipse / Circle", "ellipse",
        "Draw scalable vector ellipses and precision circles.",
        "O", "Hold Shift while dragging for a geometrically exact circle.", "shape",
    ),
    "vec_polygon": ToolPreviewSpec(
        "vec_polygon", "Polygon", "polygon",
        "Create regular multi-sided vector shapes (hexagons, triangles, more).",
        "", "Change the number of sides in the tool options bar.", "shape",
    ),
    "vec_star": ToolPreviewSpec(
        "vec_star", "Star", "star",
        "Create sharp or badge-style vector stars with editable point counts.",
        "", "Great for emblems, seals, badges, and laser ornaments.", "shape",
    ),
    "vec_line": ToolPreviewSpec(
        "vec_line", "Line", "line",
        "Draw straight vector line segments for guides, cuts, or schematics.",
        "", "Hold Shift to snap lines cleanly to 45° increments.", "shape",
    ),
    "vec_text": ToolPreviewSpec(
        "vec_text", "Text Tool", "text",
        "Place editable vector typography with font, weight, and spacing controls.",
        "T", "Select text afterward to adjust font, size, fill, and stroke.", "text",
    ),
    "vec_vtext": ToolPreviewSpec(
        "vec_vtext", "Vertical Text", "text_vertical",
        "Place vertically stacked editable vector lettering.",
        "", "Ideal for posters, signage, bookmarks, and vertical laser engravings.", "text",
    ),
    "vec_text_path": ToolPreviewSpec(
        "vec_text_path", "Text on Path", "text_path",
        "Wrap editable text smoothly along any vector circle or Bézier curve.",
        "", "Click any existing circle, arc, or path to place curved text.", "text",
    ),
    # --- Trace, Measure & Navigate ---
    "trace_tool": ToolPreviewSpec(
        "trace_tool", "Trace Studio", "ws_trace",
        "Convert a raster image, logo, or sketch into precision editable vector paths.",
        "X", "Click your image or press Ctrl+Alt+T to launch the dedicated Trace Studio.", "trace",
    ),
    "measure": ToolPreviewSpec(
        "measure", "Measure & Caliper", "measure",
        "Measure exact pixel & millimeter distances and angles on the canvas.",
        "", "Drag between two points to inspect width, height, mm, and angle.", "measure",
    ),
    "zoom": ToolPreviewSpec(
        "zoom", "Zoom", "zoom",
        "Zoom in or out smoothly to inspect fine pixel or vector detail.",
        "Z", "Click to zoom in, Alt+Click to zoom out, or Ctrl+0 to fit.", "navigate",
    ),
    "hand": ToolPreviewSpec(
        "hand", "Hand (Pan)", "hand",
        "Pan smoothly around zoomed-in artwork without moving layers.",
        "H", "Hold Space from any tool to temporarily pan the canvas.", "navigate",
    ),
    "rotate_canvas": ToolPreviewSpec(
        "rotate_canvas", "Rotate Canvas View", "rotate_view",
        "Rotate the viewport preview angle for comfortable drawing.",
        "", "Hold Shift to snap in 15° steps; double-click to reset to 0°.", "navigate",
    ),
    # --- Contextual Workspace Quick Actions ---
    "act:cutout": ToolPreviewSpec(
        "act:cutout", "Remove Background", "ws_cutout",
        "Automatically separate the subject from its background using local AI.",
        "", "Preview with the Before/After split slider before applying.", "cutout",
    ),
    "act:adjust": ToolPreviewSpec(
        "act:adjust", "Photo Adjustments", "adjust",
        "Open non-destructive exposure, tone, white balance, curves, and HSL.",
        "", "All adjustments stay editable until you choose to bake them.", "compare",
    ),
    "act:compare": ToolPreviewSpec(
        "act:compare", "Before / After Compare", "compare",
        "Split the canvas to compare your original image against live edits.",
        "", "Drag the center handle left and right across the canvas.", "compare",
    ),
    "act:fill_stroke": ToolPreviewSpec(
        "act:fill_stroke", "Fill, Stroke & Gradient", "gradient",
        "Focus Fill, Stroke, and Gradient controls for the selected vector.",
        "", "Supports solid colors, linear gradients, and radial gradients.", "shape",
    ),
    "act:trace_bw": ToolPreviewSpec(
        "act:trace_bw", "Threshold Trace (B&W)", "contrast",
        "Trace high-contrast logos and silhouettes into clean black vector shapes.",
        "", "Great for stamps, decals, vinyl cuts, and laser engravings.", "trace",
    ),
    "act:trace_color": ToolPreviewSpec(
        "act:trace_color", "Color Layer Trace", "palette",
        "Separate multi-color artwork into stacked editable vector color layers.",
        "", "Adjust the Colors slider to simplify or preserve color detail.", "trace",
    ),
    "act:trace_center": ToolPreviewSpec(
        "act:trace_center", "Centerline Trace", "curves",
        "Extract single-line strokes from sketches, handwriting, and line art.",
        "", "Ideal for laser scoring, pen plotters, and CNC engraving.", "trace",
    ),
    "act:trace_preview": ToolPreviewSpec(
        "act:trace_preview", "Live Trace Preview", "eye",
        "Render a live vector preview overlay directly on top of your source image.",
        "", "Tweak Detail and Smoothing before clicking Apply.", "trace",
    ),
    "act:laser_import": ToolPreviewSpec(
        "act:laser_import", "Import Artwork", "import",
        "Import an image, SVG, or CAD DXF file into the active laser bed.",
        "Ctrl+Shift+I", "SVG and DXF files import as directly editable vector layers.", "laser",
    ),
    "act:laser_ops": ToolPreviewSpec(
        "act:laser_ops", "Laser Operations", "sliders",
        "Assign Cut, Score, Engrave, and Mark power/speed settings by color.",
        "", "Select vector shapes first, then click a color role to assign.", "laser",
    ),
    "act:laser_opt": ToolPreviewSpec(
        "act:laser_opt", "Optimize Laser Paths", "optimize",
        "Remove duplicates, join open endpoints, and sort inner-first cut order.",
        "", "Reduces wasted laser travel time and prevents double-burn edges.", "laser",
    ),
    "act:laser_check": ToolPreviewSpec(
        "act:laser_check", "Check Geometry", "warning",
        "Inspect paths for overlapping lines, tiny fragments, and open shapes.",
        "", "Click any flagged issue to highlight it directly on the canvas.", "laser",
    ),
    # --- Motion Workspace Tools ---
    "motion:select": ToolPreviewSpec(
        "motion:select", "Select & Transform", "select",
        "Select a layer on the timeline to animate position, scale, and rotation.",
        "", "Edit any animated value at a new time to auto-insert a keyframe.", "motion",
    ),
    "motion:keyframe": ToolPreviewSpec(
        "motion:keyframe", "Insert Transform Keyframe", "keyframe",
        "Record a keyframe for Position, Scale, Rotation, and Opacity at playhead.",
        "K", "Move the playhead to another timestamp and edit values to animate.", "motion",
    ),
    "motion:path": ToolPreviewSpec(
        "motion:path", "Toggle Motion Path", "mode_motion",
        "Show or hide the animated trajectory spline on the composition canvas.",
        "", "Appears whenever a layer has 2+ Position keyframes.", "motion",
    ),
    "motion:preset": ToolPreviewSpec(
        "motion:preset", "Motion Presets", "sparkle",
        "Insert editable Fade, Pop Scale, Slide, Spin, or Typewriter keyframes.",
        "", "All preset keyframes remain fully editable on the timeline.", "motion",
    ),
    "motion:edit_canvas": ToolPreviewSpec(
        "motion:edit_canvas", "Edit Artwork in Vector/Raster", "edit",
        "Jump back to the canvas to modify shapes or pixels without losing keyframes.",
        "", "Your animation timeline stays preserved inside the document.", "shape",
    ),
    # --- Video Workspace Tools ---
    "video:select": ToolPreviewSpec(
        "video:select", "Select & Move Clips", "select",
        "Drag clips horizontally on the timeline or drag right edges to trim.",
        "V", "Click any clip to inspect speed, color, transitions, and audio.", "blade",
    ),
    "video:blade": ToolPreviewSpec(
        "video:blade", "Blade / Split Clip", "split_clip",
        "Split the selected video or audio clip cleanly at the red playhead.",
        "S", "Scrub the playhead to the exact cut point, then click Split.", "blade",
    ),
    "video:import": ToolPreviewSpec(
        "video:import", "Import Media", "import",
        "Add MP4/MOV/WebM videos, WAV/MP3 audio tracks, or images to your library.",
        "", "Double-click any media item to append it directly to the timeline.", "blade",
    ),
    "video:title": ToolPreviewSpec(
        "video:title", "Add Title Overlay", "text",
        "Insert an editable text title card on the overlay track at playhead.",
        "T", "Customize title text, font size, color, and fade transitions.", "text",
    ),
    "video:canvas": ToolPreviewSpec(
        "video:canvas", "Add Canvas Graphic", "image",
        "Import your current LaserCraft artwork directly onto the video timeline.",
        "", "Great for animated logos, watermarks, and lower-third graphics.", "cutout",
    ),
    "video:transition": ToolPreviewSpec(
        "video:transition", "Apply Fade / Dissolve", "transition",
        "Add a smooth fade-in and fade-out transition to the selected clip.",
        "", "Switch between Fade, Dissolve, Wipe Left, and Slide Up in Inspector.", "compare",
    ),
    "video:color": ToolPreviewSpec(
        "video:color", "Clip Color Correction", "adjust",
        "Adjust Brightness, Contrast, Saturation, and Temperature per clip.",
        "", "Applied non-destructively in real time during preview and render.", "compare",
    ),
    "video:audio": ToolPreviewSpec(
        "video:audio", "Audio Volume & Fades", "audio",
        "Adjust clip volume, mute, and smooth audio fade-in / fade-out.",
        "", "Audio tracks mix cleanly into MP4, MOV, and WebM renders.", "blade",
    ),
}


def get_tool_preview(tool_id: str, fallback_info: dict[str, str] | None = None) -> ToolPreviewSpec:
    spec = TOOL_PREVIEWS.get(tool_id)
    if spec is not None:
        if fallback_info and "shortcut" in fallback_info:
            real_sc = str(fallback_info.get("shortcut") or "")
            if real_sc != spec.shortcut:
                from dataclasses import replace as _dc_replace

                spec = _dc_replace(spec, shortcut=real_sc)
        return spec
    info = fallback_info or {}
    return ToolPreviewSpec(
        id=tool_id,
        name=info.get("name", tool_id.replace("_", " ").title()),
        icon=info.get("icon", "select"),
        description=info.get("tooltip") or info.get("name", "Creative studio tool."),
        shortcut=info.get("shortcut", ""),
        tip="",
        demo_kind="shape",
    )


# ----------------------------------------------------------------------------
# Lightweight Procedural Mini-Demo Canvas (228 x 82 px)
# ----------------------------------------------------------------------------
class _MiniDemoStage(QWidget):
    """Crisp, theme-aware procedural visual demonstration for hover preview cards."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(228, 82)
        self._kind: str = "shape"
        self._phase: float = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_demo(self, kind: str) -> None:
        self._kind = kind
        # Start near mid-cycle (50/50 split / visible curve) so frame 0 is immediately informative
        self._phase = 0.25
        p = preferences.current()
        animate = bool(p.animations_enabled and not p.reduced_motion and not p.minimal_effects_mode)
        if animate:
            self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def stop(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.016) % 1.0
        self.update()

    def paintEvent(self, event) -> None:
        pal = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

        # Stage background
        bg = QColor(pal.pasteboard if pal.dark else pal.field)
        p.setBrush(bg)
        p.setPen(QPen(QColor(pal.border), 1.0))
        p.drawRoundedRect(r, 6, 6)

        inner = r.adjusted(6, 6, -6, -6)
        p.setClipRect(inner)
        # Smooth ping-pong & loop helpers
        t = self._phase
        ease = 0.5 - 0.5 * math.cos(t * 2.0 * math.pi)
        accent = QColor(pal.accent)
        accent2 = QColor(pal.accent_secondary)
        fg = QColor(pal.text)
        dim = QColor(pal.text_dim)

        kind = self._kind
        if kind == "crop":
            self._draw_mini_photo(p, inner, pal)
            ins = 6.0 + 18.0 * ease
            cr = inner.adjusted(ins * 1.4, ins * 0.65, -ins * 1.2, -ins * 0.55)
            # Dim outside crop
            dim_path = QPainterPath()
            dim_path.addRect(inner)
            hole = QPainterPath()
            hole.addRect(cr)
            p.fillPath(dim_path.subtracted(hole), QColor(0, 0, 0, 125))
            p.setPen(QPen(accent, 1.6, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(cr)
            # Rule of thirds
            p.setPen(QPen(QColor(255, 255, 255, 70), 0.8))
            for k in (1 / 3, 2 / 3):
                p.drawLine(QPointF(cr.left() + cr.width() * k, cr.top()), QPointF(cr.left() + cr.width() * k, cr.bottom()))
                p.drawLine(QPointF(cr.left(), cr.top() + cr.height() * k), QPointF(cr.right(), cr.top() + cr.height() * k))

        elif kind == "straighten":
            ang = 11.0 * (1.0 - ease)
            p.save()
            c = inner.center()
            p.translate(c)
            p.rotate(ang)
            p.translate(-c)
            self._draw_mini_photo(p, inner.adjusted(26, 8, -26, -8), pal)
            p.restore()
            p.setPen(QPen(accent, 1.5, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(inner.left() + 18, inner.center().y()), QPointF(inner.right() - 18, inner.center().y()))

        elif kind == "perspective":
            skew = 18.0 * (1.0 - ease)
            tl = QPointF(inner.left() + 34 + skew, inner.top() + 8)
            tr = QPointF(inner.right() - 34 - skew, inner.top() + 8)
            br = QPointF(inner.right() - 26, inner.bottom() - 8)
            bl = QPointF(inner.left() + 26, inner.bottom() - 8)
            poly = QPolygonF([tl, tr, br, bl])
            fill = QColor(accent)
            fill.setAlpha(42)
            p.setBrush(fill)
            p.setPen(QPen(accent, 1.6))
            p.drawPolygon(poly)
            for pt in (tl, tr, br, bl):
                p.setBrush(QColor(pal.panel))
                p.drawEllipse(pt, 3.2, 3.2)

        elif kind == "select_marquee":
            self._draw_mini_photo(p, inner.adjusted(10, 4, -10, -4), pal)
            sr = QRectF(inner.left() + 34, inner.top() + 14, 42 + 78 * ease, 24 + 26 * ease)
            fill = QColor(accent)
            fill.setAlpha(38)
            p.setBrush(fill)
            pen = QPen(QColor("#ffffff"), 1.4, Qt.PenStyle.DashLine)
            pen.setDashOffset(t * 16.0)
            p.setPen(pen)
            p.drawRect(sr)

        elif kind == "select_lasso":
            self._draw_mini_photo(p, inner.adjusted(10, 4, -10, -4), pal)
            cx, cy = inner.center().x(), inner.center().y()
            path = QPainterPath()
            steps = max(4, int(24 * max(0.15, ease)))
            for i in range(steps + 1):
                a = (i / 24.0) * 2.0 * math.pi
                rx = 42.0 + 9.0 * math.sin(a * 3.0)
                ry = 22.0 + 4.0 * math.cos(a * 2.0)
                pt = QPointF(cx + rx * math.cos(a), cy + ry * math.sin(a))
                if i == 0:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
            pen = QPen(accent, 1.6, Qt.PenStyle.DashLine)
            pen.setDashOffset(t * 14.0)
            p.setPen(pen)
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 35))
            p.drawPath(path)

        elif kind == "select_wand":
            # Color blocks; middle region glows when clicked
            cols = ["#334155", "#0ea5e9", "#f59e0b"]
            bw = inner.width() / 3.0
            for idx, hc in enumerate(cols):
                br = QRectF(inner.left() + idx * bw + 4, inner.top() + 8, bw - 8, inner.height() - 16)
                p.setBrush(QColor(hc))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(br, 5, 5)
                if idx == 1:
                    glow = QColor("#ffffff")
                    glow.setAlpha(int(45 + 95 * ease))
                    p.setBrush(glow)
                    pen = QPen(QColor("#ffffff"), 1.6, Qt.PenStyle.DashLine)
                    pen.setDashOffset(t * 12.0)
                    p.setPen(pen)
                    p.drawRoundedRect(br, 5, 5)
                    # Sparkle star at center
                    cx, cy = br.center().x(), br.center().y()
                    p.setPen(QPen(QColor("#ffffff"), 1.6))
                    p.drawLine(QPointF(cx - 5, cy), QPointF(cx + 5, cy))
                    p.drawLine(QPointF(cx, cy - 5), QPointF(cx, cy + 5))

        elif kind == "brush":
            path = QPainterPath(QPointF(inner.left() + 18, inner.bottom() - 16))
            path.cubicTo(
                QPointF(inner.left() + 72, inner.top() + 6),
                QPointF(inner.right() - 72, inner.bottom() - 4),
                QPointF(inner.right() - 18, inner.top() + 16),
            )
            sub = QPainterPath()
            n = max(2, int(36 * max(0.1, t)))
            for i in range(n + 1):
                pt = path.pointAtPercent(i / 36.0)
                if i == 0:
                    sub.moveTo(pt)
                else:
                    sub.lineTo(pt)
            p.setPen(QPen(accent, 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(sub)
            tip = path.pointAtPercent(min(1.0, n / 36.0))
            p.setPen(QPen(fg, 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(tip, 5.5, 5.5)

        elif kind == "eraser":
            # Checkerboard underneath + colored pill progressively erased
            self._draw_checker(p, inner.adjusted(14, 10, -14, -10), pal)
            bar = inner.adjusted(24, 18, -24, -18)
            cut_x = bar.left() + bar.width() * (0.2 + 0.65 * ease)
            p.setBrush(accent2)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(cut_x, bar.top(), bar.right() - cut_x, bar.height()), 5, 5)
            p.setPen(QPen(QColor(pal.danger), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cut_x, bar.center().y()), 8.0, 8.0)

        elif kind == "retouch":
            self._draw_mini_photo(p, inner.adjusted(10, 4, -10, -4), pal)
            spot = QPointF(inner.center().x() + 26, inner.center().y() - 2)
            src = QPointF(inner.center().x() - 34, inner.center().y() - 2)
            # Fading blemish spot
            blem = QColor("#111827")
            blem.setAlpha(int(210 * (1.0 - ease)))
            p.setBrush(blem)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(spot, 7.0, 7.0)
            # Source crosshair & target circle
            p.setPen(QPen(accent, 1.3))
            p.drawLine(QPointF(src.x() - 5, src.y()), QPointF(src.x() + 5, src.y()))
            p.drawLine(QPointF(src.x(), src.y() - 5), QPointF(src.x(), src.y() + 5))
            p.setPen(QPen(accent2, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(spot, 9.5, 9.5)

        elif kind == "cutout":
            split_x = inner.left() + inner.width() * (0.18 + 0.64 * ease)
            # Left: original with background
            p.save()
            p.setClipRect(QRectF(inner.left(), inner.top(), split_x - inner.left(), inner.height()))
            p.fillRect(inner, QColor("#3b82f6" if pal.dark else "#60a5fa"))
            self._draw_silhouette(p, inner.center(), QColor("#f59e0b"))
            p.restore()
            # Right: transparent checkerboard + clean cutout subject
            p.save()
            p.setClipRect(QRectF(split_x, inner.top(), inner.right() - split_x, inner.height()))
            self._draw_checker(p, inner, pal)
            self._draw_silhouette(p, inner.center(), QColor("#f59e0b"))
            p.restore()
            p.setPen(QPen(accent, 1.6))
            p.drawLine(QPointF(split_x, inner.top()), QPointF(split_x, inner.bottom()))

        elif kind in ("pen", "node"):
            p0 = QPointF(inner.left() + 22, inner.bottom() - 16)
            p1 = QPointF(inner.center().x(), inner.top() + 18)
            p2 = QPointF(inner.right() - 22, inner.bottom() - 16)
            lift = 16.0 + 18.0 * ease if kind == "node" else 28.0 * ease
            c1 = QPointF(p1.x() - 34, p1.y() - lift * 0.25)
            c2 = QPointF(p1.x() + 34, p1.y() + lift * 0.25)
            path = QPainterPath(p0)
            path.quadTo(c1, p1)
            path.quadTo(c2, p2)
            p.setPen(QPen(accent, 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            # Handle tangent bar
            p.setPen(QPen(accent2, 1.1))
            p.drawLine(c1, c2)
            for hpt in (c1, c2):
                p.setBrush(accent2)
                p.drawEllipse(hpt, 2.8, 2.8)
            for apt in (p0, p1, p2):
                p.setBrush(QColor(pal.panel))
                p.setPen(QPen(fg, 1.4))
                p.drawRect(QRectF(apt.x() - 3, apt.y() - 3, 6, 6))

        elif kind == "shape":
            w = 36.0 + 84.0 * ease
            h = 22.0 + 28.0 * ease
            sr = QRectF(inner.center().x() - w * 0.5, inner.center().y() - h * 0.5, w, h)
            fill = QColor(accent)
            fill.setAlpha(55)
            p.setBrush(fill)
            p.setPen(QPen(accent, 1.8))
            p.drawRoundedRect(sr, 6, 6)
            for pt in (sr.topLeft(), sr.topRight(), sr.bottomLeft(), sr.bottomRight()):
                p.setBrush(QColor(pal.panel))
                p.drawRect(QRectF(pt.x() - 2.5, pt.y() - 2.5, 5, 5))

        elif kind == "text":
            full = "LaserCraft"
            n = max(1, int(round(len(full) * (0.2 + 0.8 * ease))))
            f = QFont()
            f.setPixelSize(22)
            f.setBold(True)
            p.setFont(f)
            p.setPen(fg)
            txt = full[:n]
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter, txt)
            tw = p.fontMetrics().horizontalAdvance(txt)
            cx = inner.center().x() + tw * 0.5 + 3
            p.setPen(QPen(accent, 2.0))
            p.drawLine(QPointF(cx, inner.center().y() - 12), QPointF(cx, inner.center().y() + 12))

        elif kind == "trace":
            split_x = inner.left() + inner.width() * (0.15 + 0.70 * ease)
            # Left: pixelated block star/badge
            p.save()
            p.setClipRect(QRectF(inner.left(), inner.top(), split_x - inner.left(), inner.height()))
            self._draw_silhouette(p, inner.center(), dim)
            p.restore()
            # Right: clean vector outline + anchor nodes
            p.save()
            p.setClipRect(QRectF(split_x, inner.top(), inner.right() - split_x, inner.height()))
            p.setPen(QPen(accent, 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            c = inner.center()
            p.drawEllipse(c, 22, 22)
            for a_deg in (0, 90, 180, 270):
                rad = math.radians(a_deg)
                np_pt = QPointF(c.x() + 22 * math.cos(rad), c.y() + 22 * math.sin(rad))
                p.setBrush(QColor(pal.panel))
                p.drawRect(QRectF(np_pt.x() - 2.5, np_pt.y() - 2.5, 5, 5))
            p.restore()
            p.setPen(QPen(accent2, 1.5))
            p.drawLine(QPointF(split_x, inner.top()), QPointF(split_x, inner.bottom()))

        elif kind == "laser":
            # Inner score cyan circle + outer red cut rect + glowing laser dot tracing
            c = inner.center()
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#38bdf8"), 1.4))
            p.drawEllipse(c, 14, 14)
            outer = QRectF(c.x() - 48, c.y() - 24, 96, 48)
            p.setPen(QPen(QColor("#ef4444"), 1.8))
            p.drawRoundedRect(outer, 6, 6)
            a = t * 2.0 * math.pi
            lx = c.x() + 48 * math.cos(a)
            ly = c.y() + 24 * math.sin(a)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#fbbf24"))
            p.drawEllipse(QPointF(lx, ly), 4.5, 4.5)

        elif kind == "measure":
            p0 = QPointF(inner.left() + 26, inner.center().y() + 6)
            p1 = QPointF(inner.left() + 72 + 106 * ease, inner.center().y() + 6)
            p.setPen(QPen(accent, 1.8))
            p.drawLine(p0, p1)
            p.drawLine(QPointF(p0.x(), p0.y() - 7), QPointF(p0.x(), p0.y() + 7))
            p.drawLine(QPointF(p1.x(), p1.y() - 7), QPointF(p1.x(), p1.y() + 7))
            mm = (p1.x() - p0.x()) * 0.42
            f = QFont()
            f.setPixelSize(10)
            f.setBold(True)
            p.setFont(f)
            p.setPen(fg)
            p.drawText(QRectF(inner.left(), inner.top() + 4, inner.width(), 18), Qt.AlignmentFlag.AlignCenter, f"{mm:.1f} mm")

        elif kind == "motion":
            path = QPainterPath(QPointF(inner.left() + 24, inner.bottom() - 16))
            path.cubicTo(
                QPointF(inner.left() + 72, inner.top() + 8),
                QPointF(inner.right() - 72, inner.top() + 8),
                QPointF(inner.right() - 24, inner.bottom() - 16),
            )
            p.setPen(QPen(accent, 1.5, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            for frac in (0.0, 1.0):
                kp = path.pointAtPercent(frac)
                dia = QPolygonF([QPointF(kp.x(), kp.y() - 4), QPointF(kp.x() + 4, kp.y()), QPointF(kp.x(), kp.y() + 4), QPointF(kp.x() - 4, kp.y())])
                p.setBrush(QColor(pal.warning))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawPolygon(dia)
            cur = path.pointAtPercent(ease)
            p.setBrush(accent)
            p.setPen(QPen(fg, 1.2))
            p.drawRoundedRect(QRectF(cur.x() - 10, cur.y() - 8, 20, 16), 4, 4)

        elif kind == "blade":
            gap = 12.0 * ease
            mid = inner.center().x()
            left_r = QRectF(inner.left() + 14, inner.center().y() - 12, mid - inner.left() - 16 - gap * 0.5, 24)
            right_r = QRectF(mid + 2 + gap * 0.5, inner.center().y() - 12, inner.right() - mid - 16 - gap * 0.5, 24)
            p.setBrush(QColor("#2563eb"))
            p.setPen(QPen(QColor("#93c5fd"), 1.0))
            p.drawRoundedRect(left_r, 4, 4)
            p.drawRoundedRect(right_r, 4, 4)
            p.setPen(QPen(QColor(pal.danger), 1.8, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(mid, inner.top() + 6), QPointF(mid, inner.bottom() - 6))

        elif kind == "eyedropper":
            swatches = ["#ef4444", "#f59e0b", "#10b981", "#3b82f6", "#8b5cf6"]
            sw = (inner.width() - 32) / len(swatches)
            pick = int(t * len(swatches)) % len(swatches)
            for i, hc in enumerate(swatches):
                sr = QRectF(inner.left() + 16 + i * sw, inner.top() + 14, sw - 4, 24)
                p.setBrush(QColor(hc))
                p.setPen(QPen(fg if i == pick else Qt.GlobalColor.transparent, 1.6))
                p.drawRoundedRect(sr, 4, 4)
            p.setBrush(QColor(swatches[pick]))
            p.setPen(QPen(fg, 1.2))
            p.drawRoundedRect(QRectF(inner.center().x() - 34, inner.bottom() - 22, 68, 16), 4, 4)

        elif kind == "compare":
            split_x = inner.left() + inner.width() * (0.2 + 0.6 * ease)
            p.save()
            p.setClipRect(QRectF(inner.left(), inner.top(), split_x - inner.left(), inner.height()))
            self._draw_mini_photo(p, inner, pal, muted=True)
            p.restore()
            p.save()
            p.setClipRect(QRectF(split_x, inner.top(), inner.right() - split_x, inner.height()))
            self._draw_mini_photo(p, inner, pal, muted=False)
            p.restore()
            p.setPen(QPen(accent, 1.8))
            p.drawLine(QPointF(split_x, inner.top()), QPointF(split_x, inner.bottom()))

        else:  # navigate
            sc = 0.78 + 0.32 * ease
            bw, bh = 84.0 * sc, 48.0 * sc
            br = QRectF(inner.center().x() - bw * 0.5, inner.center().y() - bh * 0.5, bw, bh)
            self._draw_mini_photo(p, br, pal)
            p.setPen(QPen(accent, 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(br)

        p.end()

    @staticmethod
    def _draw_checker(p: QPainter, rect: QRectF, pal: theme.ThemeSpec) -> None:
        c1 = QColor("#242834" if pal.dark else "#e5e7eb")
        c2 = QColor("#1a1d26" if pal.dark else "#f8fafc")
        sz = 8.0
        y = rect.top()
        row = 0
        while y < rect.bottom():
            x = rect.left()
            col = row % 2
            while x < rect.right():
                p.fillRect(QRectF(x, y, sz, sz), c1 if col % 2 == 0 else c2)
                x += sz
                col += 1
            y += sz
            row += 1

    @staticmethod
    def _draw_mini_photo(p: QPainter, rect: QRectF, pal: theme.ThemeSpec, muted: bool = False) -> None:
        sky = QColor("#475569" if muted else "#1d4ed8")
        sun = QColor("#94a3b8" if muted else "#fbbf24")
        mnt = QColor("#334155" if muted else "#0f766e")
        p.fillRect(rect, sky)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sun)
        p.drawEllipse(QPointF(rect.right() - rect.width() * 0.24, rect.top() + rect.height() * 0.28), 7.5, 7.5)
        p.setBrush(mnt)
        poly = QPolygonF([
            QPointF(rect.left(), rect.bottom()),
            QPointF(rect.left() + rect.width() * 0.34, rect.top() + rect.height() * 0.42),
            QPointF(rect.left() + rect.width() * 0.62, rect.bottom() - rect.height() * 0.16),
            QPointF(rect.left() + rect.width() * 0.78, rect.top() + rect.height() * 0.48),
            QPointF(rect.right(), rect.bottom()),
        ])
        p.drawPolygon(poly)

    @staticmethod
    def _draw_silhouette(p: QPainter, center: QPointF, color: QColor) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(center, 22.0, 22.0)


# ----------------------------------------------------------------------------
# Hover Preview Popover Card + Delayed Hover Coordinator
# ----------------------------------------------------------------------------
class ToolPreviewCard(QFrame):
    """Elegant compact floating preview card shown on hover over a tool button."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setObjectName("ToolPreviewCard")
        self.setFixedWidth(252)
        self._on_enter_cb = None
        self._on_leave_cb = None
        self._theme_sig: tuple[str, str, str, int] | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(7)

        # Header row: Icon + Name + Shortcut badge
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(7)
        self.lbl_icon = QLabel()
        self.lbl_icon.setFixedSize(18, 18)
        hdr.addWidget(self.lbl_icon)
        self.lbl_name = QLabel("")
        self.lbl_name.setObjectName("PreviewTitle")
        hdr.addWidget(self.lbl_name, 1)
        self.lbl_shortcut = QLabel("")
        self.lbl_shortcut.setObjectName("KbdBadge")
        hdr.addWidget(self.lbl_shortcut)
        lay.addLayout(hdr)

        # Short beginner-friendly description
        self.lbl_desc = QLabel("")
        self.lbl_desc.setObjectName("PreviewDesc")
        self.lbl_desc.setWordWrap(True)
        lay.addWidget(self.lbl_desc)

        # Miniature procedural animation stage
        self.demo = _MiniDemoStage()
        lay.addWidget(self.demo, 0, Qt.AlignmentFlag.AlignHCenter)

        # Optional one-line practical tip
        self.lbl_tip = QLabel("")
        self.lbl_tip.setObjectName("Hint")
        self.lbl_tip.setWordWrap(True)
        lay.addWidget(self.lbl_tip)

    def _sync_theme_qss(self) -> None:
        pal = theme.current()
        sig = (pal.key, pal.panel, pal.accent, pal.font_size)
        if sig == self._theme_sig:
            return
        self._theme_sig = sig
        r = max(6, min(14, pal.corner_radius + 2))
        fpx = max(10, pal.font_size)
        self.setStyleSheet(
            f"QFrame#ToolPreviewCard {{ background: {pal.panel}; border: 1px solid {pal.border_strong}; border-radius: {r}px; }}"
            f"QLabel {{ background: transparent; color: {pal.text}; font-size: {fpx}px; }}"
            f"QLabel#PreviewTitle {{ color: {pal.text}; font-size: {fpx + 1}px; font-weight: 700; }}"
            f"QLabel#PreviewDesc {{ color: {pal.text_dim}; font-size: {max(10, fpx - 1)}px; }}"
            f"QLabel#Hint {{ color: {pal.text_faint}; font-size: {max(10, fpx - 1)}px; }}"
            f"QLabel#KbdBadge {{ background: {pal.panel_alt}; border: 1px solid {pal.border}; border-radius: 4px; "
            f"padding: 1px 6px; color: {pal.text_dim}; font-family: {theme.MONO_FONT_STACK}; "
            f"font-size: {max(9, fpx - 2)}px; font-weight: 600; }}"
        )

    def load_spec(self, spec: ToolPreviewSpec) -> None:
        self._sync_theme_qss()
        self.lbl_icon.setPixmap(icons.pixmap(spec.icon, 16, theme.current().accent))
        self.lbl_name.setText(spec.name)
        if spec.shortcut:
            self.lbl_shortcut.setText(spec.shortcut)
            self.lbl_shortcut.setVisible(True)
        else:
            self.lbl_shortcut.setVisible(False)
        self.lbl_desc.setText(spec.description)
        self.demo.set_demo(spec.demo_kind)
        if spec.tip:
            self.lbl_tip.setText(f"Tip: {spec.tip}")
            self.lbl_tip.setVisible(True)
        else:
            self.lbl_tip.setVisible(False)
        self.adjustSize()

    def hideEvent(self, event) -> None:
        self.demo.stop()
        super().hideEvent(event)

    def enterEvent(self, event) -> None:
        if self._on_enter_cb:
            self._on_enter_cb()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._on_leave_cb:
            self._on_leave_cb()
        super().leaveEvent(event)


class ToolPreviewManager(QObject):
    """Coordinates delayed non-intrusive hover previews across any number of tool buttons."""

    def __init__(self, delay_ms: int = 520, hide_delay_ms: int = 180, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._delay_ms = delay_ms
        self._hide_delay_ms = hide_delay_ms
        self._card: ToolPreviewCard | None = None
        self._pending_btn: QWidget | None = None
        self._pending_spec: ToolPreviewSpec | None = None
        self._registered: dict[int, tuple[QWidget, ToolPreviewSpec]] = {}

        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.setInterval(delay_ms)
        self._show_timer.timeout.connect(self._show_now)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(hide_delay_ms)
        self._hide_timer.timeout.connect(self.hide_now)

    def attach(self, widget: QWidget, spec: ToolPreviewSpec) -> None:
        """Register or update ``widget`` for interactive delayed hover previews & accessible metadata."""
        widget.setAccessibleName(spec.name)
        widget.setAccessibleDescription(spec.description)
        # Keep short fallback tooltip disabled when interactive hover previews are active so two popups never collide
        widget.setToolTip("")
        wid = id(widget)
        is_new = wid not in self._registered
        self._registered[wid] = (widget, spec)
        if is_new:
            widget.installEventFilter(self)
            widget.destroyed.connect(lambda _o=None, _wid=wid: self._on_widget_destroyed(_wid))

    def _on_widget_destroyed(self, wid: int) -> None:
        self._registered.pop(wid, None)
        if self._pending_btn is not None and id(self._pending_btn) == wid:
            self._show_timer.stop()
            self._pending_btn = None
            self._pending_spec = None

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        entry = self._registered.get(id(obj))
        if entry is None:
            return False
        widget, spec = entry
        et = event.type()
        if et == QEvent.Type.Enter:
            if not getattr(preferences.current(), "show_tool_previews", True):
                # Fall back to lightweight standard tooltip if user disabled rich previews
                sc = f" ({spec.shortcut})" if spec.shortcut else ""
                widget.setToolTip(f"{spec.name}{sc} — {spec.description}")
                return False
            widget.setToolTip("")
            self._hide_timer.stop()
            self._pending_btn = widget
            self._pending_spec = spec
            # If card is already visible, wait slightly shorter (260ms) so browsing feels crisp without flicker
            self._show_timer.start(260 if (self._card and self._card.isVisible()) else self._delay_ms)
        elif et == QEvent.Type.Leave:
            self._show_timer.stop()
            self._hide_timer.start(self._hide_delay_ms)
        elif et in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
            QEvent.Type.ContextMenu,
            QEvent.Type.Hide,
            QEvent.Type.Wheel,
        ):
            self.hide_now()
        return False

    def _ensure_card(self) -> ToolPreviewCard:
        if self._card is None:
            self._card = ToolPreviewCard()
            self._card._on_enter_cb = self._hide_timer.stop
            self._card._on_leave_cb = lambda: self._hide_timer.start(self._hide_delay_ms)
        return self._card

    def _show_now(self) -> None:
        if self._pending_btn is None or self._pending_spec is None:
            return
        try:
            if not self._pending_btn.isVisible():
                return
        except RuntimeError:
            self._pending_btn = None
            return
        card = self._ensure_card()
        card.load_spec(self._pending_spec)
        # Position intelligently to the right of the anchor button (or left if near right screen edge)
        anchor = self._pending_btn
        pos = anchor.mapToGlobal(QPoint(anchor.width() + 10, -8))
        screen = anchor.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if pos.x() + card.width() > avail.right() - 8:
                pos = anchor.mapToGlobal(QPoint(-card.width() - 10, -8))
            x = max(avail.left() + 6, min(pos.x(), avail.right() - card.width() - 6))
            y = max(avail.top() + 6, min(pos.y(), avail.bottom() - card.height() - 6))
            pos = QPoint(x, y)
        card.move(pos)
        card.show()

    def hide_now(self) -> None:
        self._show_timer.stop()
        self._hide_timer.stop()
        self._pending_btn = None
        if self._card is not None and self._card.isVisible():
            self._card.hide()


_shared_preview_mgr: ToolPreviewManager | None = None


def preview_manager() -> ToolPreviewManager:
    global _shared_preview_mgr
    if _shared_preview_mgr is None:
        _shared_preview_mgr = ToolPreviewManager()
    return _shared_preview_mgr
