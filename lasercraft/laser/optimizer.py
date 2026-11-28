"""Laser cutting & engraving optimizer, presets, raster prep, and preview renderer.

Provides:
* Industry presets (:data:`LASER_PRESETS`) for LightBurn, Glowforge, xTool
  Creative Space, RDWorks / Ruida, Engraving Photo Prep, and Line-Art Cut.
* Vector optimization (:func:`optimize_for_laser`): duplicate segment removal,
  open path endpoint joining, Ramer-Douglas-Peucker simplification, hairline
  stroke normalization, and inner-first nearest-neighbor path ordering.
* Color/operation classification (:func:`classify_laser_op`,
  :func:`separate_by_color`).
* Raster engraving preparation (:func:`prepare_raster_for_engraving`) with
  threshold, adaptive, Floyd-Steinberg, Jarvis-Judice-Ninke, Bayer halftone,
  and line-art sketch extraction.
* Visual cut/score/engrave + rapid-travel preview renderer
  (:func:`render_cut_engrave_preview`).
"""

from __future__ import annotations

import copy
import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from PIL import Image
from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

from lasercraft.core.document import VectorLayer
from lasercraft.laser.validator import EPS, Point, flatten_subpath
from lasercraft.vector.model import (
    Node,
    PathShape,
    Shape,
    SubPath,
    is_identity,
    iter_leaf_shapes,
)


# ----------------------------------------------------------------------------
# Laser Presets
# ----------------------------------------------------------------------------
@dataclass
class LaserPreset:
    """Configuration preset targeting a specific laser software or workflow."""

    name: str
    software: str  # "LightBurn" | "Glowforge" | "xTool" | "RDWorks" | "Generic"
    description: str
    cut_color: str = "#FF0000"
    score_color: str = "#0000FF"
    engrave_color: str = "#000000"
    cut_stroke_mm: float = 0.1
    unit: str = "mm"  # "mm" | "px"
    dpi: float = 96.0
    remove_duplicates: bool = True
    join_open_tol: float = 0.8
    simplify_tol: float = 0.35
    order_paths: bool = True
    separate_by_color: bool = True


LASER_PRESETS: dict[str, LaserPreset] = {
    "lightburn": LaserPreset(
        name="LightBurn",
        software="LightBurn",
        description="Standard LightBurn SVG workflow (96 DPI, mm, color-coded cut/score/engrave layers).",
        cut_color="#FF0000",
        score_color="#0000FF",
        engrave_color="#000000",
        cut_stroke_mm=0.1,
        unit="mm",
        dpi=96.0,
        remove_duplicates=True,
        join_open_tol=0.8,
        simplify_tol=0.35,
        order_paths=True,
        separate_by_color=True,
    ),
    "glowforge": LaserPreset(
        name="Glowforge",
        software="Glowforge",
        description="Glowforge App compatible SVG (96 DPI, distinct stroke/fill colors per operation).",
        cut_color="#FF0000",
        score_color="#0000FF",
        engrave_color="#000000",
        cut_stroke_mm=0.1,
        unit="mm",
        dpi=96.0,
        remove_duplicates=True,
        join_open_tol=0.6,
        simplify_tol=0.4,
        order_paths=True,
        separate_by_color=True,
    ),
    "xtool": LaserPreset(
        name="xTool Creative Space",
        software="xTool",
        description="xTool Creative Space SVG preset (96 DPI, mm, deduplicated and ordered cuts).",
        cut_color="#FF0000",
        score_color="#0000FF",
        engrave_color="#000000",
        cut_stroke_mm=0.1,
        unit="mm",
        dpi=96.0,
        remove_duplicates=True,
        join_open_tol=0.8,
        simplify_tol=0.35,
        order_paths=True,
        separate_by_color=True,
    ),
    "rdworks": LaserPreset(
        name="RDWorks / Ruida",
        software="RDWorks",
        description="RDWorks / Ruida controller preset (72 DPI, ultra-fine hairline strokes, inner-first).",
        cut_color="#FF0000",
        score_color="#0000FF",
        engrave_color="#000000",
        cut_stroke_mm=0.05,
        unit="mm",
        dpi=72.0,
        remove_duplicates=True,
        join_open_tol=1.0,
        simplify_tol=0.5,
        order_paths=True,
        separate_by_color=True,
    ),
    "engraving_photo": LaserPreset(
        name="Engraving Photo Prep",
        software="Generic",
        description="High-contrast raster/vector engraving prep preserving fine detail without simplification.",
        cut_color="#FF0000",
        score_color="#0000FF",
        engrave_color="#000000",
        cut_stroke_mm=0.1,
        unit="mm",
        dpi=96.0,
        remove_duplicates=False,
        join_open_tol=0.0,
        simplify_tol=0.0,
        order_paths=False,
        separate_by_color=False,
    ),
    "line_art_cut": LaserPreset(
        name="Line-Art Cut",
        software="Generic",
        description="Aggressive duplicate removal, open-path joining, and node simplification for line art.",
        cut_color="#FF0000",
        score_color="#0000FF",
        engrave_color="#000000",
        cut_stroke_mm=0.1,
        unit="mm",
        dpi=96.0,
        remove_duplicates=True,
        join_open_tol=1.5,
        simplify_tol=0.6,
        order_paths=True,
        separate_by_color=False,
    ),
}


@dataclass
class OptimizeOptions:
    """Parameters controlling :func:`optimize_for_laser`."""

    remove_duplicates: bool = True
    dup_tolerance: float = 0.5
    join_open_paths: bool = True
    join_tolerance: float = 1.0
    simplify: bool = True
    simplify_tolerance: float = 0.4
    normalize_strokes: bool = True
    cut_stroke_mm: float = 0.1
    dpi: float = 96.0
    order_paths: bool = True
    inner_first: bool = True
    separate_by_color: bool = False

    @classmethod
    def from_preset(cls, preset: LaserPreset) -> "OptimizeOptions":
        return cls(
            remove_duplicates=preset.remove_duplicates,
            join_open_paths=preset.join_open_tol > 0.0,
            join_tolerance=max(0.0, preset.join_open_tol),
            simplify=preset.simplify_tol > 0.0,
            simplify_tolerance=max(0.0, preset.simplify_tol),
            normalize_strokes=True,
            cut_stroke_mm=preset.cut_stroke_mm,
            dpi=preset.dpi,
            order_paths=preset.order_paths,
            inner_first=True,
            separate_by_color=preset.separate_by_color,
        )


# ----------------------------------------------------------------------------
# Color & operation classification
# ----------------------------------------------------------------------------
def _parse_hex_rgb(color: Any) -> tuple[int, int, int] | None:
    if not isinstance(color, str):
        return None
    raw = color.strip()
    if not raw or raw.lower() in ("none", "transparent"):
        return None
    s = raw.lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) >= 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except ValueError:
            pass
    qc = QColor(raw)
    if qc.isValid():
        return qc.red(), qc.green(), qc.blue()
    return None


def _normalize_color_hex(color: Any) -> str:
    rgb = _parse_hex_rgb(color)
    if rgb is None:
        return "NONE"
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def classify_laser_op(shape: Shape) -> str:
    """Classify a shape as ``"cut"``, ``"score"``, or ``"engrave"``.

    * Explicit ``shape.meta["laser_op"]`` takes precedence when set.
    * Filled shapes are classified as ``"engrave"``.
    * Stroke-only shapes with dashed lines or blue stroke are ``"score"``.
    * Stroke-only shapes with red/hairline/other strokes are ``"cut"``.
    """
    explicit = shape.meta.get("laser_op")
    if explicit in ("cut", "score", "engrave"):
        return explicit

    st = shape.style
    has_fill = st.fill is not None and st.fill_opacity > 0 and st.opacity > 0
    has_stroke = st.stroke is not None and st.stroke_width > 0 and st.stroke_opacity > 0 and st.opacity > 0

    if has_fill:
        return "engrave"

    if has_stroke:
        if st.dash:
            return "score"
        rgb = _parse_hex_rgb(st.stroke)
        if rgb is not None:
            r, g, b = rgb
            if b > 140 and b > r * 1.4 and b > g * 1.2:
                return "score"
            if r > 140 and r > g * 1.4 and r > b * 1.4:
                return "cut"
        return "cut"

    return "cut"


def separate_by_color(layers: list[VectorLayer]) -> list[VectorLayer]:
    """Split shapes across layers into distinct :class:`VectorLayer`s by op & color.

    Each resulting layer is tagged with ``layer.meta["laser_op"]``
    (``"cut"`` | ``"score"`` | ``"engrave"``) and ``layer.meta["laser_color"]``.
    Layers are ordered in standard laser execution order: engrave -> score -> cut.
    """
    groups: dict[tuple[str, str], list[Shape]] = defaultdict(list)

    for layer in layers:
        if not layer.visible:
            continue
        for leaf, parent_matrix in iter_leaf_shapes(layer.shapes, visible_only=True):
            cloned = leaf.clone()
            if not is_identity(parent_matrix):
                cloned.apply_matrix(parent_matrix)
            op = classify_laser_op(cloned)
            raw_color = cloned.style.fill if op == "engrave" else cloned.style.stroke
            color_key = _normalize_color_hex(raw_color)
            groups[(op, color_key)].append(cloned)

    op_order = {"engrave": 0, "score": 1, "cut": 2}
    out_layers: list[VectorLayer] = []
    for (op, color_key), shapes in sorted(
        groups.items(), key=lambda kv: (op_order.get(kv[0][0], 9), kv[0][1])
    ):
        label = op.capitalize()
        name = f"{label} ({color_key})" if color_key != "NONE" else label
        vlayer = VectorLayer(
            name=name,
            shapes=shapes,
            meta={"laser_op": op, "laser_color": color_key},
        )
        out_layers.append(vlayer)
    return out_layers


# ----------------------------------------------------------------------------
# Geometry helpers for optimization
# ----------------------------------------------------------------------------
def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _node_pt(n: Node) -> Point:
    return (n.x, n.y)


def _reverse_subpath(sp: SubPath) -> SubPath:
    rev_nodes: list[Node] = []
    for n in reversed(sp.nodes):
        rev_nodes.append(
            Node(
                x=n.x,
                y=n.y,
                in_x=n.out_x,
                in_y=n.out_y,
                out_x=n.in_x,
                out_y=n.in_y,
                kind=n.kind,
            )
        )
    return SubPath(nodes=rev_nodes, closed=sp.closed)


def _segment_midpoint(a: Node, b: Node) -> Point:
    if a.has_out or b.has_in:
        # Evaluate cubic Bezier at t = 0.5
        x = 0.125 * a.x + 0.375 * a.out_x + 0.375 * b.in_x + 0.125 * b.x
        y = 0.125 * a.y + 0.375 * a.out_y + 0.375 * b.in_y + 0.125 * b.y
        return (x, y)
    return ((a.x + b.x) * 0.5, (a.y + b.y) * 0.5)


def _deduplicate_segments(
    shapes: list[PathShape],
    seen_buckets_by_op: dict[str, dict[tuple[int, int], list[tuple[Point, Point, Point]]]],
    tol: float,
) -> tuple[list[PathShape], int]:
    """Remove duplicate cut/score segments per op, breaking subpaths where duplicates occur."""
    cell = max(16.0, tol * 16.0)
    removed = 0
    out_shapes: list[PathShape] = []

    def _is_seen(
        buckets: dict[tuple[int, int], list[tuple[Point, Point, Point]]],
        p1: Point,
        p2: Point,
        mid: Point,
    ) -> bool:
        gx = int(math.floor(mid[0] / cell))
        gy = int(math.floor(mid[1] / cell))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for q1, q2, qm in buckets.get((gx + dx, gy + dy), ()):
                    if _dist(mid, qm) > tol:
                        continue
                    if (_dist(p1, q1) <= tol and _dist(p2, q2) <= tol) or (
                        _dist(p1, q2) <= tol and _dist(p2, q1) <= tol
                    ):
                        return True
        return False

    def _mark_seen(
        buckets: dict[tuple[int, int], list[tuple[Point, Point, Point]]],
        p1: Point,
        p2: Point,
        mid: Point,
    ) -> None:
        gx = int(math.floor(mid[0] / cell))
        gy = int(math.floor(mid[1] / cell))
        buckets[(gx, gy)].append((p1, p2, mid))

    for ps in shapes:
        op = classify_laser_op(ps)
        # Skip fill-only engrave shapes so filled geometry isn't torn open or collided with cut outlines
        if op == "engrave":
            out_shapes.append(ps)
            continue
        buckets = seen_buckets_by_op[op]
        new_subpaths: list[SubPath] = []
        for sp in ps.subpaths:
            if len(sp.nodes) < 2:
                continue
            segs = list(sp.segments())
            kept_flags: list[bool] = []
            for a, b in segs:
                p1, p2 = _node_pt(a), _node_pt(b)
                if _dist(p1, p2) <= EPS and not a.has_out and not b.has_in:
                    kept_flags.append(False)
                    continue
                mid = _segment_midpoint(a, b)
                if _is_seen(buckets, p1, p2, mid):
                    kept_flags.append(False)
                    removed += 1
                else:
                    _mark_seen(buckets, p1, p2, mid)
                    kept_flags.append(True)

            if all(kept_flags):
                new_subpaths.append(sp)
                continue
            if not any(kept_flags):
                continue

            # Rebuild contiguous kept segment runs strictly for THIS subpath
            sp_runs: list[SubPath] = []
            current_nodes: list[Node] = []
            for keep, (a, b) in zip(kept_flags, segs):
                if keep:
                    if not current_nodes:
                        start_node = copy.deepcopy(a)
                        start_node.in_x, start_node.in_y = start_node.x, start_node.y
                        current_nodes.append(start_node)
                    else:
                        current_nodes[-1].out_x, current_nodes[-1].out_y = a.out_x, a.out_y
                    end_node = copy.deepcopy(b)
                    end_node.out_x, end_node.out_y = end_node.x, end_node.y
                    current_nodes.append(end_node)
                else:
                    if len(current_nodes) >= 2:
                        sp_runs.append(SubPath(nodes=current_nodes, closed=False))
                    current_nodes = []
            if len(current_nodes) >= 2:
                sp_runs.append(SubPath(nodes=current_nodes, closed=False))

            # If original subpath was closed and both its first and last runs survived, merge wrap-around
            if sp.closed and len(sp_runs) >= 2 and kept_flags[0] and kept_flags[-1]:
                last_sp = sp_runs.pop()
                first_sp = sp_runs[0]
                if _dist(_node_pt(last_sp.nodes[-1]), _node_pt(first_sp.nodes[0])) <= tol:
                    if last_sp.nodes[-1].has_in:
                        first_sp.nodes[0].in_x = first_sp.nodes[0].x + (last_sp.nodes[-1].in_x - last_sp.nodes[-1].x)
                        first_sp.nodes[0].in_y = first_sp.nodes[0].y + (last_sp.nodes[-1].in_y - last_sp.nodes[-1].y)
                    else:
                        first_sp.nodes[0].in_x, first_sp.nodes[0].in_y = first_sp.nodes[0].x, first_sp.nodes[0].y
                    merged_nodes = last_sp.nodes[:-1] + first_sp.nodes
                    sp_runs[0] = SubPath(nodes=merged_nodes, closed=False)
                else:
                    sp_runs.append(last_sp)

            new_subpaths.extend(sp_runs)

        if new_subpaths:
            ps.subpaths = new_subpaths
            out_shapes.append(ps)

    return out_shapes, removed


def _join_open_subpaths(shapes: list[PathShape], tol: float) -> tuple[list[PathShape], int]:
    """Join open subpaths whose endpoints touch within ``tol`` (same style/op)."""
    joined_count = 0

    # Group open subpaths across shapes sharing the same style/op key
    def _style_key(ps: PathShape) -> tuple[str, str, str, float, tuple[float, ...]]:
        return (
            classify_laser_op(ps),
            _normalize_color_hex(ps.style.stroke),
            _normalize_color_hex(ps.style.fill),
            round(ps.style.stroke_width, 3),
            tuple(round(v, 3) for v in (ps.style.dash or ())),
        )

    closed_shapes: list[PathShape] = []
    open_groups: dict[tuple[str, str, str, float, tuple[float, ...]], list[tuple[PathShape, SubPath]]] = defaultdict(list)

    for ps in shapes:
        closed_subs: list[SubPath] = []
        for sp in ps.subpaths:
            if len(sp.nodes) < 2:
                continue
            if sp.closed:
                closed_subs.append(sp)
            elif len(sp.nodes) >= 3 and _dist(_node_pt(sp.nodes[0]), _node_pt(sp.nodes[-1])) <= tol:
                # Close nearly-closed single subpath
                if sp.nodes[-1].has_in:
                    sp.nodes[0].in_x = sp.nodes[0].x + (sp.nodes[-1].in_x - sp.nodes[-1].x)
                    sp.nodes[0].in_y = sp.nodes[0].y + (sp.nodes[-1].in_y - sp.nodes[-1].y)
                else:
                    sp.nodes[0].in_x, sp.nodes[0].in_y = sp.nodes[0].x, sp.nodes[0].y
                sp.nodes.pop()
                sp.closed = True
                closed_subs.append(sp)
                joined_count += 1
            else:
                open_groups[_style_key(ps)].append((ps, sp))
        if closed_subs:
            ps_copy = copy.copy(ps)
            ps_copy.subpaths = closed_subs
            closed_shapes.append(ps_copy)

    for _key, items in open_groups.items():
        if not items:
            continue
        template_shape = items[0][0]
        pool = [sp for _, sp in items]

        changed = True
        while changed and len(pool) > 1:
            changed = False
            i = 0
            while i < len(pool):
                a = pool[i]
                if a.closed or len(a.nodes) < 2:
                    i += 1
                    continue
                a_start = _node_pt(a.nodes[0])
                a_end = _node_pt(a.nodes[-1])
                merged_idx = -1
                for j in range(i + 1, len(pool)):
                    b = pool[j]
                    if b.closed or len(b.nodes) < 2:
                        continue
                    b_start = _node_pt(b.nodes[0])
                    b_end = _node_pt(b.nodes[-1])

                    if _dist(a_end, b_start) <= tol:
                        if b.nodes[0].has_out:
                            a.nodes[-1].out_x = a.nodes[-1].x + (b.nodes[0].out_x - b.nodes[0].x)
                            a.nodes[-1].out_y = a.nodes[-1].y + (b.nodes[0].out_y - b.nodes[0].y)
                        else:
                            a.nodes[-1].out_x, a.nodes[-1].out_y = a.nodes[-1].x, a.nodes[-1].y
                        a.nodes.extend(b.nodes[1:])
                        merged_idx = j
                        break
                    if _dist(a_end, b_end) <= tol:
                        b_rev = _reverse_subpath(b)
                        if b_rev.nodes[0].has_out:
                            a.nodes[-1].out_x = a.nodes[-1].x + (b_rev.nodes[0].out_x - b_rev.nodes[0].x)
                            a.nodes[-1].out_y = a.nodes[-1].y + (b_rev.nodes[0].out_y - b_rev.nodes[0].y)
                        else:
                            a.nodes[-1].out_x, a.nodes[-1].out_y = a.nodes[-1].x, a.nodes[-1].y
                        a.nodes.extend(b_rev.nodes[1:])
                        merged_idx = j
                        break
                    if _dist(a_start, b_end) <= tol:
                        if b.nodes[-1].has_in:
                            a.nodes[0].in_x = a.nodes[0].x + (b.nodes[-1].in_x - b.nodes[-1].x)
                            a.nodes[0].in_y = a.nodes[0].y + (b.nodes[-1].in_y - b.nodes[-1].y)
                        else:
                            a.nodes[0].in_x, a.nodes[0].in_y = a.nodes[0].x, a.nodes[0].y
                        a.nodes = b.nodes[:-1] + a.nodes
                        merged_idx = j
                        break
                    if _dist(a_start, b_start) <= tol:
                        b_rev = _reverse_subpath(b)
                        if b_rev.nodes[-1].has_in:
                            a.nodes[0].in_x = a.nodes[0].x + (b_rev.nodes[-1].in_x - b_rev.nodes[-1].x)
                            a.nodes[0].in_y = a.nodes[0].y + (b_rev.nodes[-1].in_y - b_rev.nodes[-1].y)
                        else:
                            a.nodes[0].in_x, a.nodes[0].in_y = a.nodes[0].x, a.nodes[0].y
                        a.nodes = b_rev.nodes[:-1] + a.nodes
                        merged_idx = j
                        break

                if merged_idx >= 0:
                    pool.pop(merged_idx)
                    joined_count += 1
                    changed = True
                    # Check if the merged path now closes onto itself
                    if len(a.nodes) >= 3 and _dist(_node_pt(a.nodes[0]), _node_pt(a.nodes[-1])) <= tol:
                        if a.nodes[-1].has_in:
                            a.nodes[0].in_x = a.nodes[0].x + (a.nodes[-1].in_x - a.nodes[-1].x)
                            a.nodes[0].in_y = a.nodes[0].y + (a.nodes[-1].in_y - a.nodes[-1].y)
                        else:
                            a.nodes[0].in_x, a.nodes[0].in_y = a.nodes[0].x, a.nodes[0].y
                        a.nodes.pop()
                        a.closed = True
                        joined_count += 1
                else:
                    i += 1

        for sp in pool:
            new_ps = PathShape(
                style=template_shape.style.copy(),
                name=template_shape.name,
                visible=template_shape.visible,
                locked=template_shape.locked,
                meta=copy.deepcopy(template_shape.meta),
                subpaths=[sp],
            )
            closed_shapes.append(new_ps)

    return closed_shapes, joined_count


def _rdp_points(pts: list[Point], eps: float) -> list[Point]:
    """Iterative Ramer-Douglas-Peucker polyline simplification (bounded segment distance)."""
    n = len(pts)
    if n <= 2 or eps <= 0.0:
        return pts

    keep = [False] * n
    keep[0] = True
    keep[-1] = True
    stack: list[tuple[int, int]] = [(0, n - 1)]

    while stack:
        lo, hi = stack.pop()
        if hi - lo <= 1:
            continue
        ax, ay = pts[lo]
        bx, by = pts[hi]
        dx, dy = bx - ax, by - ay
        seg_len2 = dx * dx + dy * dy

        max_dist = -1.0
        max_idx = -1
        for k in range(lo + 1, hi):
            px, py = pts[k]
            if seg_len2 < EPS * EPS:
                d = math.hypot(px - ax, py - ay)
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len2))
                d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d > max_dist:
                max_dist = d
                max_idx = k

        if max_dist > eps and max_idx > lo:
            keep[max_idx] = True
            stack.append((lo, max_idx))
            stack.append((max_idx, hi))

    return [pts[i] for i in range(n) if keep[i]]


def _simplify_subpath(sp: SubPath, tol: float) -> SubPath:
    """Simplify polyline subpaths using RDP while preserving cubic Bezier subpaths."""
    if tol <= 0.0 or len(sp.nodes) <= 3:
        return sp
    has_curves = any(n.has_in or n.has_out for n in sp.nodes)
    if has_curves:
        return sp

    pts = [_node_pt(n) for n in sp.nodes]
    if sp.closed:
        pts.append(pts[0])
    simplified = _rdp_points(pts, tol)
    if sp.closed:
        if len(simplified) >= 2 and _dist(simplified[0], simplified[-1]) <= EPS:
            simplified.pop()
        if len(simplified) < 3:
            return sp
    elif len(simplified) < 2:
        return sp
    return SubPath(nodes=[Node(x, y) for x, y in simplified], closed=sp.closed)


def _compute_travel_distance(layers: list[VectorLayer]) -> float:
    travel = 0.0
    head: Point = (0.0, 0.0)
    for layer in layers:
        if not layer.visible:
            continue
        for leaf, parent_matrix in iter_leaf_shapes(layer.shapes, visible_only=True):
            ps = leaf.to_path_shape()
            if not is_identity(parent_matrix):
                ps.apply_matrix(parent_matrix)
                ps.bake_transform()
            for sp in ps.subpaths:
                if not sp.nodes:
                    continue
                start = _node_pt(sp.nodes[0])
                end = start if sp.closed else _node_pt(sp.nodes[-1])
                travel += _dist(head, start)
                head = end
    return travel


def _count_nodes(layers: list[VectorLayer]) -> int:
    total = 0
    for layer in layers:
        if not layer.visible:
            continue
        for leaf, _ in iter_leaf_shapes(layer.shapes, visible_only=True):
            total += leaf.node_count()
    return total


def _subpath_ring_path(sp: SubPath) -> QPainterPath:
    from lasercraft.vector.model import subpaths_to_qpath

    return subpaths_to_qpath([sp], fill_rule="nonzero")


def _rect_encloses(outer, inner) -> bool:
    return (
        outer.left() <= inner.left() + EPS
        and outer.right() >= inner.right() - EPS
        and outer.top() <= inner.top() + EPS
        and outer.bottom() >= inner.bottom() - EPS
        and (outer.width() * outer.height() > inner.width() * inner.height() + EPS)
    )


def _order_subpaths_inner_first(ps: PathShape) -> None:
    """Order closed subpaths within a single PathShape inner-holes-first."""
    if len(ps.subpaths) <= 1:
        return
    m = len(ps.subpaths)
    rings = [_subpath_ring_path(sp) for sp in ps.subpaths]
    rects = [r.boundingRect() for r in rings]
    depths = [0] * m
    for i, sp in enumerate(ps.subpaths):
        if not sp.nodes:
            continue
        pt = QPointF(sp.nodes[0].x, sp.nodes[0].y)
        for j, sp_j in enumerate(ps.subpaths):
            if i == j or not sp_j.closed:
                continue
            if _rect_encloses(rects[j], rects[i]) and rings[j].contains(pt):
                depths[i] += 1
    if any(depths):
        order = sorted(range(m), key=lambda idx: -depths[idx])
        ps.subpaths = [ps.subpaths[idx] for idx in order]


def _order_shapes_for_laser(shapes: list[PathShape], inner_first: bool = True) -> list[PathShape]:
    """Order shapes inner-holes-first and by nearest-neighbor travel distance."""
    if inner_first:
        for ps in shapes:
            _order_subpaths_inner_first(ps)
    if len(shapes) <= 1:
        return shapes

    n = len(shapes)
    qpaths = [s.path() for s in shapes]
    bounds = [qp.boundingRect() for qp in qpaths]
    # Build individual closed-ring paths (WindingFill) so shapes inside a compound ring's hole are detected as nested
    closed_rings: list[list[tuple[QPainterPath, Any]]] = []
    for s in shapes:
        rings_s = []
        for sp in s.subpaths:
            if sp.closed and sp.nodes:
                rp = _subpath_ring_path(sp)
                rings_s.append((rp, rp.boundingRect()))
        closed_rings.append(rings_s)

    # Compute nesting depth: how many other closed shapes contain this shape
    depths = [0] * n
    if inner_first:
        sample_pts: list[QPointF | None] = []
        for s in shapes:
            if s.subpaths and s.subpaths[0].nodes:
                nd = s.subpaths[0].nodes[0]
                sample_pts.append(QPointF(nd.x, nd.y))
            else:
                sample_pts.append(None)

        for i in range(n):
            pt = sample_pts[i]
            if pt is None:
                continue
            bi = bounds[i]
            for j in range(n):
                if i == j or not closed_rings[j]:
                    continue
                if _rect_encloses(bounds[j], bi):
                    if any(_rect_encloses(rb, bi) and rp.contains(pt) for rp, rb in closed_rings[j]):
                        depths[i] += 1

    # Group by descending depth (innermost holes first) and apply nearest-neighbor within each group
    by_depth: dict[int, list[int]] = defaultdict(list)
    for idx, d in enumerate(depths):
        by_depth[d].append(idx)

    ordered: list[PathShape] = []
    head: Point = (0.0, 0.0)

    def _shape_endpoints(ps: PathShape) -> tuple[Point, Point]:
        if not ps.subpaths or not ps.subpaths[0].nodes:
            return (0.0, 0.0), (0.0, 0.0)
        first_sp = ps.subpaths[0]
        last_sp = ps.subpaths[-1]
        start = _node_pt(first_sp.nodes[0])
        end = _node_pt(last_sp.nodes[0]) if last_sp.closed else _node_pt(last_sp.nodes[-1])
        return start, end

    for depth in sorted(by_depth.keys(), reverse=True):
        remaining = list(by_depth[depth])
        while remaining:
            best_pos = 0
            best_dist = float("inf")
            best_reverse = False
            for pos, idx in enumerate(remaining):
                ps = shapes[idx]
                start, end = _shape_endpoints(ps)
                d_fwd = _dist(head, start)
                if d_fwd < best_dist:
                    best_dist = d_fwd
                    best_pos = pos
                    best_reverse = False
                # For single open subpath, consider reversing it if end is closer
                if len(ps.subpaths) == 1 and not ps.subpaths[0].closed:
                    d_rev = _dist(head, end)
                    if d_rev < best_dist:
                        best_dist = d_rev
                        best_pos = pos
                        best_reverse = True

            chosen_idx = remaining.pop(best_pos)
            chosen = shapes[chosen_idx]
            if best_reverse and len(chosen.subpaths) == 1 and not chosen.subpaths[0].closed:
                chosen.subpaths[0] = _reverse_subpath(chosen.subpaths[0])
            ordered.append(chosen)
            _, head = _shape_endpoints(chosen)

    return ordered


# ----------------------------------------------------------------------------
# Public optimizer API
# ----------------------------------------------------------------------------
def optimize_for_laser(
    layers: list[VectorLayer],
    options: OptimizeOptions | None = None,
) -> tuple[list[VectorLayer], dict[str, Any]]:
    """Optimize vector layers for laser cutting and engraving.

    Returns ``(new_layers, stats)`` without mutating the input layers.
    ``stats`` contains ``removed_duplicates``, ``joined_paths``, ``nodes_before``,
    ``nodes_after``, ``travel_before``, and ``travel_after``.
    """
    opts = options or OptimizeOptions()

    nodes_before = _count_nodes(layers)
    travel_before = _compute_travel_distance(layers)
    total_removed_dups = 0
    total_joined = 0

    hairline_px = opts.cut_stroke_mm * opts.dpi / 25.4
    seen_buckets_by_op: dict[str, dict[tuple[int, int], list[tuple[Point, Point, Point]]]] = defaultdict(
        lambda: defaultdict(list)
    )

    new_layers: list[VectorLayer] = []
    for layer in layers:
        if not layer.visible:
            continue

        # Flatten leaf shapes into document-space PathShapes
        path_shapes: list[PathShape] = []
        for leaf, parent_matrix in iter_leaf_shapes(layer.shapes, visible_only=True):
            ps = leaf.to_path_shape()
            if not is_identity(parent_matrix):
                ps.apply_matrix(parent_matrix)
                ps.bake_transform()
            path_shapes.append(ps)

        # 1. Remove duplicate lines/segments (per cut/score op; engrave fills preserved)
        if opts.remove_duplicates and path_shapes:
            path_shapes, removed = _deduplicate_segments(
                path_shapes, seen_buckets_by_op, opts.dup_tolerance
            )
            total_removed_dups += removed

        # 2. Join near-touching open path endpoints
        if opts.join_open_paths and opts.join_tolerance > 0.0 and path_shapes:
            path_shapes, joined = _join_open_subpaths(path_shapes, opts.join_tolerance)
            total_joined += joined

        # 3. Simplify excessive nodes (RDP)
        if opts.simplify and opts.simplify_tolerance > 0.0:
            for ps in path_shapes:
                ps.subpaths = [_simplify_subpath(sp, opts.simplify_tolerance) for sp in ps.subpaths]

        # 4. Normalize stroke widths for cut/score paths
        if opts.normalize_strokes:
            for ps in path_shapes:
                op = classify_laser_op(ps)
                if op in ("cut", "score") and ps.style.stroke is not None and ps.style.stroke_width > 0:
                    ps.style.stroke_width = hairline_px

        # 5. Order paths (inner holes first + nearest-neighbor)
        if opts.order_paths and path_shapes:
            path_shapes = _order_shapes_for_laser(path_shapes, inner_first=opts.inner_first)

        new_layer = VectorLayer(
            name=layer.name,
            visible=layer.visible,
            locked=layer.locked,
            opacity=layer.opacity,
            blend_mode=layer.blend_mode,
            meta=copy.deepcopy(layer.meta),
            shapes=path_shapes,
        )
        new_layers.append(new_layer)

    if opts.separate_by_color:
        new_layers = separate_by_color(new_layers)
        if opts.order_paths:
            for lyr in new_layers:
                lyr.shapes = _order_shapes_for_laser(
                    [s.to_path_shape() for s in lyr.shapes],
                    inner_first=opts.inner_first,
                )

    nodes_after = _count_nodes(new_layers)
    travel_after = _compute_travel_distance(new_layers)

    stats: dict[str, Any] = {
        "removed_duplicates": total_removed_dups,
        "joined_paths": total_joined,
        "nodes_before": nodes_before,
        "nodes_after": nodes_after,
        "travel_before": round(travel_before, 2),
        "travel_after": round(travel_after, 2),
    }
    return new_layers, stats


# ----------------------------------------------------------------------------
# Raster preparation for laser engraving
# ----------------------------------------------------------------------------
_BAYER_8X8 = (
    np.array(
        [
            [0, 32, 8, 40, 2, 34, 10, 42],
            [48, 16, 56, 24, 50, 18, 58, 26],
            [12, 44, 4, 36, 14, 46, 6, 38],
            [60, 28, 52, 20, 62, 30, 54, 22],
            [3, 35, 11, 43, 1, 33, 9, 41],
            [51, 19, 59, 27, 49, 17, 57, 25],
            [15, 47, 7, 39, 13, 45, 5, 37],
            [63, 31, 55, 23, 61, 29, 53, 21],
        ],
        dtype=np.float32,
    )
    + 0.5
) * (255.0 / 64.0)


def _dither_floyd_steinberg(gray: np.ndarray, threshold: int) -> np.ndarray:
    """Fast C-accelerated Floyd-Steinberg dithering via Pillow honoring ``threshold``."""
    shifted = np.clip(np.round(gray + (128.0 - float(threshold))), 0.0, 255.0).astype(np.uint8)
    dithered = Image.fromarray(shifted, mode="L").convert("1", dither=Image.Dither.FLOYDSTEINBERG)
    return (np.asarray(dithered, dtype=np.uint8) * 255)


def _dither_jarvis(gray: np.ndarray, threshold: int) -> np.ndarray:
    h, w = gray.shape
    shifted = np.clip(gray + (128.0 - float(threshold)), 0.0, 255.0).astype(np.float32)
    buf = shifted.tolist()
    out = np.empty((h, w), dtype=np.uint8)
    thr = 128.0
    inv48 = 1.0 / 48.0

    for y in range(h):
        row0 = buf[y]
        row1 = buf[y + 1] if y + 1 < h else None
        row2 = buf[y + 2] if y + 2 < h else None
        out_row = [0] * w
        for x in range(w):
            old = row0[x]
            new = 255.0 if old >= thr else 0.0
            out_row[x] = 255 if new > 0.0 else 0
            err = (old - new) * inv48
            if err == 0.0:
                continue
            if x + 1 < w:
                row0[x + 1] += err * 7.0
            if x + 2 < w:
                row0[x + 2] += err * 5.0
            if row1 is not None:
                if x - 2 >= 0:
                    row1[x - 2] += err * 3.0
                if x - 1 >= 0:
                    row1[x - 1] += err * 5.0
                row1[x] += err * 7.0
                if x + 1 < w:
                    row1[x + 1] += err * 5.0
                if x + 2 < w:
                    row1[x + 2] += err * 3.0
            if row2 is not None:
                if x - 2 >= 0:
                    row2[x - 2] += err * 1.0
                if x - 1 >= 0:
                    row2[x - 1] += err * 3.0
                row2[x] += err * 5.0
                if x + 1 < w:
                    row2[x + 1] += err * 3.0
                if x + 2 < w:
                    row2[x + 2] += err * 1.0
        out[y] = out_row
    return out


def prepare_raster_for_engraving(
    rgba: np.ndarray,
    method: str = "floyd_steinberg",
    threshold: int = 128,
    contrast: float = 1.2,
    invert: bool = False,
) -> np.ndarray:
    """Convert an RGBA image into a 1-bit laser-engraving-ready RGBA image.

    Supported ``method`` values:
    * ``"threshold"``: global binary threshold
    * ``"adaptive"``: local Gaussian adaptive thresholding
    * ``"floyd_steinberg"``: Floyd-Steinberg error-diffusion dithering
    * ``"jarvis"``: Jarvis-Judice-Ninke error-diffusion dithering
    * ``"bayer"``: 8x8 ordered Bayer halftone dithering
    * ``"line_art"``: edge/sketch extraction (black lines on white background)
    """
    arr = np.asarray(rgba)
    if arr.ndim < 2 or arr.shape[0] == 0 or arr.shape[1] == 0:
        raise ValueError(f"Empty image array for engraving prep: {arr.shape}")
    if arr.ndim == 2:
        h, w = arr.shape
        gray = arr.astype(np.float32)
        alpha = np.full((h, w), 255, dtype=np.uint8)
    elif arr.ndim == 3 and arr.shape[2] >= 3:
        h, w = arr.shape[:2]
        rgb_f = arr[:, :, :3].astype(np.float32)
        if arr.shape[2] >= 4:
            alpha = arr[:, :, 3].copy()
            # Composite over white so transparent areas don't engrave as solid black
            a_f = alpha[:, :, None].astype(np.float32) / 255.0
            rgb_f = rgb_f * a_f + 255.0 * (1.0 - a_f)
        else:
            alpha = np.full((h, w), 255, dtype=np.uint8)
        gray = 0.299 * rgb_f[:, :, 0] + 0.587 * rgb_f[:, :, 1] + 0.114 * rgb_f[:, :, 2]
    else:
        raise ValueError(f"Unsupported image shape for engraving prep: {arr.shape}")

    # Contrast adjustment around mid-gray
    gray = np.clip((gray - 128.0) * float(contrast) + 128.0, 0.0, 255.0)
    key = method.lower().strip()
    if invert and key != "line_art":
        gray = 255.0 - gray

    if key == "threshold":
        bw = np.where(gray >= threshold, 255, 0).astype(np.uint8)
    elif key == "adaptive":
        g_u8 = gray.astype(np.uint8)
        c_offset = float((128 - threshold) / 8.0) + 4.0
        bw = cv2.adaptiveThreshold(
            g_u8,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            15,
            c_offset,
        )
    elif key == "floyd_steinberg":
        bw = _dither_floyd_steinberg(gray, threshold)
    elif key == "jarvis":
        bw = _dither_jarvis(gray, threshold)
    elif key == "bayer":
        h, w = gray.shape
        tiled = np.tile(_BAYER_8X8, (h // 8 + 1, w // 8 + 1))[:h, :w]
        shifted = np.clip(gray + (128.0 - float(threshold)), 0.0, 255.0)
        bw = np.where(shifted >= tiled, 255, 0).astype(np.uint8)
    elif key == "line_art":
        g_u8 = gray.astype(np.uint8)
        blurred = cv2.GaussianBlur(g_u8, (3, 3), 0)
        low = max(10, int(threshold * 0.5))
        high = max(low + 20, min(255, int(threshold * 1.4)))
        edges = cv2.Canny(blurred, low, high)
        # Black lines (0) on white background (255); invert after Canny when requested
        bw = np.where(edges > 0, 0, 255).astype(np.uint8)
        if invert:
            bw = (255 - bw).astype(np.uint8)
    else:
        raise ValueError(f"Unknown engraving preparation method: {method!r}")

    out = np.empty((h, w, 4), dtype=np.uint8)
    out[:, :, 0] = bw
    out[:, :, 1] = bw
    out[:, :, 2] = bw
    out[:, :, 3] = alpha
    return out


# ----------------------------------------------------------------------------
# Cut / Score / Engrave + Rapid Travel Preview Renderer
# ----------------------------------------------------------------------------
def render_cut_engrave_preview(
    width: int,
    height: int,
    layers: list[VectorLayer],
) -> np.ndarray:
    """Render an RGBA preview highlighting Cut, Score, Engrave, and rapid travel moves.

    * **Cut** paths: crisp red (``#EF4444``)
    * **Score** paths: blue (``#2563EB``)
    * **Engrave** fills: dark charcoal (``#2B2D30``)
    * **Rapid travel** moves: faint dashed green (``#22C55E``)
    """
    w = max(1, int(width))
    h = max(1, int(height))

    img = QImage(w, h, QImage.Format.Format_RGBA8888)
    img.fill(QColor(248, 249, 250, 255))

    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    cut_items: list[PathShape] = []
    score_items: list[PathShape] = []
    engrave_items: list[PathShape] = []
    travel_segments: list[tuple[Point, Point]] = []

    head: Point = (0.0, 0.0)
    for layer in layers:
        if not layer.visible:
            continue
        for leaf, parent_matrix in iter_leaf_shapes(layer.shapes, visible_only=True):
            ps = leaf.to_path_shape()
            if not is_identity(parent_matrix):
                ps.apply_matrix(parent_matrix)
                ps.bake_transform()
            op = classify_laser_op(ps)
            if op == "engrave":
                engrave_items.append(ps)
            elif op == "score":
                score_items.append(ps)
            else:
                cut_items.append(ps)

            for sp in ps.subpaths:
                pts = flatten_subpath(sp, max_seg_len=8.0)
                if not pts:
                    continue
                start = pts[0]
                end = pts[0] if sp.closed else pts[-1]
                if _dist(head, start) > 0.5:
                    travel_segments.append((head, start))
                head = end

    # 1. Engrave fills (dark charcoal)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(43, 45, 48, 220))
    for ps in engrave_items:
        painter.drawPath(ps.local_path())

    # 2. Rapid travel moves (faint dashed green)
    travel_pen = QPen(QColor(34, 197, 94, 130), 1.0, Qt.PenStyle.DashLine)
    travel_pen.setDashPattern([4.0, 4.0])
    painter.setPen(travel_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for p1, p2 in travel_segments:
        painter.drawLine(QPointF(p1[0], p1[1]), QPointF(p2[0], p2[1]))

    # 3. Score paths (blue)
    score_pen = QPen(QColor(37, 99, 235, 240), 1.5, Qt.PenStyle.SolidLine)
    score_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    score_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(score_pen)
    for ps in score_items:
        painter.drawPath(ps.local_path())

    # 4. Cut paths (crisp red)
    cut_pen = QPen(QColor(239, 68, 68, 255), 1.75, Qt.PenStyle.SolidLine)
    cut_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    cut_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(cut_pen)
    for ps in cut_items:
        painter.drawPath(ps.local_path())

    painter.end()

    ptr = img.bits()
    ptr.setsize(h * img.bytesPerLine())
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape((h, img.bytesPerLine()))
    return np.ascontiguousarray(arr[:, : w * 4].reshape((h, w, 4)).copy())
