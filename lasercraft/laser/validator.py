"""Laser cutting & engraving vector validator.

Flattens vector shapes from :class:`~lasercraft.core.document.VectorLayer`
instances into document-space polylines and checks for common laser-cutting
defects: duplicate lines, collinear overlapping paths, open cut paths,
self-intersections, stray tiny paths, excessive node counts, and unstyled
(invisible) paths.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

from lasercraft.core.document import VectorLayer
from lasercraft.vector.model import (
    Node,
    PathShape,
    Shape,
    SubPath,
    is_identity,
    iter_leaf_shapes,
)

Point = tuple[float, float]
Segment = tuple[Point, Point]

EPS = 1e-6


@dataclass
class LaserIssue:
    """Single diagnostic issue found during laser validation."""

    severity: str  # "error" | "warning" | "info"
    code: str
    message: str
    layer_id: str
    shape_id: str
    location: Point | None = None
    highlight_segments: list[Segment] = field(default_factory=list)


@dataclass
class ValidationReport:
    """Aggregated validation results and laser path metrics."""

    issues: list[LaserIssue] = field(default_factory=list)
    total_paths: int = 0
    total_nodes: int = 0
    closed_paths: int = 0
    open_paths: int = 0
    cut_length_px: float = 0.0
    travel_length_px: float = 0.0
    estimated_seconds: float = 0.0
    counts_by_code: dict[str, int] = field(default_factory=dict)

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warning")


# ----------------------------------------------------------------------------
# Geometry helpers
# ----------------------------------------------------------------------------
def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _sample_cubic(a: Node, b: Node, max_seg_len: float = 4.0) -> list[Point]:
    """Sample a cubic Bezier segment ``a -> b`` into polyline points (excluding ``a``)."""
    p0 = (a.x, a.y)
    p1 = (a.out_x, a.out_y)
    p2 = (b.in_x, b.in_y)
    p3 = (b.x, b.y)

    ctrl_len = _dist(p0, p1) + _dist(p1, p2) + _dist(p2, p3)
    if ctrl_len < EPS:
        return []
    steps = max(8, min(64, int(math.ceil(ctrl_len / max_seg_len))))
    pts: list[Point] = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1.0 - t
        mt2 = mt * mt
        t2 = t * t
        x = (
            mt2 * mt * p0[0]
            + 3.0 * mt2 * t * p1[0]
            + 3.0 * mt * t2 * p2[0]
            + t2 * t * p3[0]
        )
        y = (
            mt2 * mt * p0[1]
            + 3.0 * mt2 * t * p1[1]
            + 3.0 * mt * t2 * p2[1]
            + t2 * t * p3[1]
        )
        pts.append((x, y))
    return pts


def flatten_subpath(sp: SubPath, max_seg_len: float = 4.0) -> list[Point]:
    """Flatten a :class:`SubPath` into an ordered list of 2D points.

    If ``sp.closed`` is True, the closing point equal to the start point is
    appended at the end so consecutive pairs form all segments.
    """
    if not sp.nodes:
        return []
    pts: list[Point] = [(sp.nodes[0].x, sp.nodes[0].y)]
    for a, b in sp.segments():
        if a.has_out or b.has_in:
            pts.extend(_sample_cubic(a, b, max_seg_len=max_seg_len))
        else:
            p = (b.x, b.y)
            if _dist(pts[-1], p) > EPS:
                pts.append(p)
    return pts


def _subpath_is_effectively_closed(sp: SubPath, tol: float = 1e-2) -> bool:
    if sp.closed:
        return True
    if len(sp.nodes) >= 3:
        return _dist((sp.nodes[0].x, sp.nodes[0].y), (sp.nodes[-1].x, sp.nodes[-1].y)) <= tol
    return False


def _segment_intersection(a1: Point, a2: Point, b1: Point, b2: Point) -> Point | None:
    """Return proper intersection point of segments ``a1-a2`` and ``b1-b2``, else None.

    Shared endpoints and collinear overlaps return None (handled separately).
    """
    # Bounding box quick reject
    if (
        max(a1[0], a2[0]) < min(b1[0], b2[0]) - EPS
        or max(b1[0], b2[0]) < min(a1[0], a2[0]) - EPS
        or max(a1[1], a2[1]) < min(b1[1], b2[1]) - EPS
        or max(b1[1], b2[1]) < min(a1[1], a2[1]) - EPS
    ):
        return None

    ax, ay = a2[0] - a1[0], a2[1] - a1[1]
    bx, by = b2[0] - b1[0], b2[1] - b1[1]
    denom = ax * by - ay * bx
    if abs(denom) < 1e-9:
        return None

    dx, dy = b1[0] - a1[0], b1[1] - a1[1]
    t = (dx * by - dy * bx) / denom
    u = (dx * ay - dy * ax) / denom

    # Strict interior intersection (avoid flagging shared vertices)
    margin = 1e-4
    if margin < t < 1.0 - margin and margin < u < 1.0 - margin:
        return (a1[0] + t * ax, a1[1] + t * ay)
    return None


def _is_duplicate_segment(a1: Point, a2: Point, b1: Point, b2: Point, tol: float) -> bool:
    fwd = _dist(a1, b1) <= tol and _dist(a2, b2) <= tol
    if fwd:
        return True
    return _dist(a1, b2) <= tol and _dist(a2, b1) <= tol


def _collinear_overlap(
    a1: Point, a2: Point, b1: Point, b2: Point, tol: float
) -> Segment | None:
    """Return the overlapping sub-segment if ``a1-a2`` and ``b1-b2`` are collinear and overlap."""
    ax, ay = a2[0] - a1[0], a2[1] - a1[1]
    len_a = math.hypot(ax, ay)
    bx, by = b2[0] - b1[0], b2[1] - b1[1]
    len_b = math.hypot(bx, by)
    if len_a < EPS or len_b < EPS:
        return None

    ux, uy = ax / len_a, ay / len_a
    vx, vy = bx / len_b, by / len_b
    # Check parallelism via sin(angle)
    cross_u = abs(ux * vy - uy * vx)
    if cross_u > 0.05:  # ~2.9 degrees
        return None

    # Project b1, b2 onto a1-a2 axis to find overlap interval
    t1 = (b1[0] - a1[0]) * ux + (b1[1] - a1[1]) * uy
    t2 = (b2[0] - a1[0]) * ux + (b2[1] - a1[1]) * uy
    lo = max(0.0, min(t1, t2))
    hi = min(len_a, max(t1, t2))
    overlap_len = hi - lo
    if overlap_len <= max(tol, 0.5):
        return None

    p_lo = (a1[0] + lo * ux, a1[1] + lo * uy)
    p_hi = (a1[0] + hi * ux, a1[1] + hi * uy)
    # Check symmetric perpendicular distance at the overlap interval endpoints
    perp_lo = abs((p_lo[0] - b1[0]) * (-vy) + (p_lo[1] - b1[1]) * vx)
    perp_hi = abs((p_hi[0] - b1[0]) * (-vy) + (p_hi[1] - b1[1]) * vx)
    if perp_lo > tol or perp_hi > tol:
        return None

    return (p_lo, p_hi)


@dataclass
class _IndexedSegment:
    p1: Point
    p2: Point
    layer_id: str
    shape_id: str
    subpath_key: int
    seg_index: int
    subpath_len: int
    subpath_closed: bool
    cum_len: float = 0.0
    subpath_total_len: float = 0.0


def _has_visible_stroke(shape: Shape) -> bool:
    st = shape.style
    return st.stroke is not None and st.stroke_width > 0 and st.stroke_opacity > 0 and st.opacity > 0


def _has_visible_fill(shape: Shape) -> bool:
    st = shape.style
    return st.fill is not None and st.fill_opacity > 0 and st.opacity > 0


def _is_cut_like(shape: Shape, layer: VectorLayer) -> bool:
    op = shape.meta.get("laser_op") or layer.meta.get("laser_op")
    if op in ("cut", "score"):
        return True
    if op == "engrave":
        return False
    return _has_visible_stroke(shape) and not _has_visible_fill(shape)


# ----------------------------------------------------------------------------
# Public validator API
# ----------------------------------------------------------------------------
def validate_layers(
    layers: list[VectorLayer],
    dup_tolerance: float = 0.5,
    overlap_tolerance: float = 0.8,
    max_nodes_warn: int = 500,
) -> ValidationReport:
    """Validate vector layers for laser cutting and engraving readiness.

    Checks for duplicate segments, collinear overlapping paths, open cut paths,
    self-intersecting paths, stray tiny shapes (< 2 px perimeter), excessive
    node counts, and unstyled (zero-stroke & zero-fill) paths. Also computes
    total cut length, rapid travel distance, and estimated job time.
    """
    report = ValidationReport()
    all_segments: list[_IndexedSegment] = []
    subpath_counter = 0

    head_pos: Point = (0.0, 0.0)

    for layer in layers:
        if not layer.visible:
            continue

        for leaf, parent_matrix in iter_leaf_shapes(layer.shapes, visible_only=True):
            has_stroke = _has_visible_stroke(leaf)
            has_fill = _has_visible_fill(leaf)
            cut_like = _is_cut_like(leaf, layer)

            ps: PathShape = leaf.to_path_shape()
            if not is_identity(parent_matrix):
                ps.apply_matrix(parent_matrix)
                ps.bake_transform()

            bounds = ps.bounds()
            center: Point | None = (
                (bounds.center().x(), bounds.center().y()) if not bounds.isNull() else None
            )

            # 1. Zero stroke and zero fill check — skip invisible shape from cut/collision metrics
            if not has_stroke and not has_fill:
                report.issues.append(
                    LaserIssue(
                        severity="warning",
                        code="zero_stroke",
                        message=f"Shape '{leaf.display_name()}' has neither stroke nor fill and will be invisible to the laser.",
                        layer_id=layer.id,
                        shape_id=leaf.id,
                        location=center,
                    )
                )
                continue

            # 2. Excessive nodes check
            shape_nodes = ps.node_count()
            if shape_nodes > max_nodes_warn:
                report.issues.append(
                    LaserIssue(
                        severity="warning",
                        code="excessive_nodes",
                        message=f"Shape '{leaf.display_name()}' has {shape_nodes} nodes (limit {max_nodes_warn}); consider simplifying.",
                        layer_id=layer.id,
                        shape_id=leaf.id,
                        location=center,
                    )
                )

            shape_perimeter = 0.0
            first_point: Point | None = None

            for sp in ps.subpaths:
                if not sp.nodes:
                    continue
                pts = flatten_subpath(sp)
                if len(pts) < 2:
                    continue

                subpath_counter += 1
                sp_key = subpath_counter
                report.total_paths += 1
                report.total_nodes += len(sp.nodes)

                if first_point is None:
                    first_point = pts[0]

                is_closed = _subpath_is_effectively_closed(sp)
                if is_closed:
                    report.closed_paths += 1
                else:
                    report.open_paths += 1
                    report.issues.append(
                        LaserIssue(
                            severity="warning" if cut_like else "info",
                            code="open_path",
                            message=f"Open path in '{leaf.display_name()}' ({len(sp.nodes)} nodes).",
                            layer_id=layer.id,
                            shape_id=leaf.id,
                            location=pts[0],
                            highlight_segments=[(pts[0], pts[-1])],
                        )
                    )

                # Travel from previous head position to subpath start
                report.travel_length_px += _dist(head_pos, pts[0])

                # Build segments for this subpath
                sp_segs: list[Segment] = []
                sp_cum: list[float] = []
                sp_length = 0.0
                for idx in range(len(pts) - 1):
                    p1, p2 = pts[idx], pts[idx + 1]
                    seg_len = _dist(p1, p2)
                    if seg_len <= EPS:
                        continue
                    sp_segs.append((p1, p2))
                    sp_cum.append(sp_length + seg_len * 0.5)
                    sp_length += seg_len

                shape_perimeter += sp_length
                report.cut_length_px += sp_length
                head_pos = pts[0] if is_closed else pts[-1]

                # 3. Self-intersection test within this subpath
                n_segs = len(sp_segs)
                found_self_ix = False
                for i in range(n_segs):
                    a1, a2 = sp_segs[i]
                    for j in range(i + 2, n_segs):
                        if is_closed and i == 0 and j == n_segs - 1:
                            continue
                        b1, b2 = sp_segs[j]
                        ix = _segment_intersection(a1, a2, b1, b2)
                        if ix is not None:
                            report.issues.append(
                                LaserIssue(
                                    severity="warning",
                                    code="self_intersection",
                                    message=f"Self-intersecting path in '{leaf.display_name()}'.",
                                    layer_id=layer.id,
                                    shape_id=leaf.id,
                                    location=ix,
                                    highlight_segments=[(a1, a2), (b1, b2)],
                                )
                            )
                            found_self_ix = True
                            break
                    if found_self_ix:
                        break

                # Index cut/score segments for global duplicate & overlap double-cut checks
                if cut_like:
                    for idx, (p1, p2) in enumerate(sp_segs):
                        all_segments.append(
                            _IndexedSegment(
                                p1=p1,
                                p2=p2,
                                layer_id=layer.id,
                                shape_id=leaf.id,
                                subpath_key=sp_key,
                                seg_index=idx,
                                subpath_len=n_segs,
                                subpath_closed=is_closed,
                                cum_len=sp_cum[idx],
                                subpath_total_len=sp_length,
                            )
                        )

            # 4. Tiny stray path check (< 2 px perimeter)
            if ps.subpaths and shape_perimeter < 2.0:
                report.issues.append(
                    LaserIssue(
                        severity="warning",
                        code="tiny_path",
                        message=f"Tiny stray shape '{leaf.display_name()}' ({shape_perimeter:.2f} px perimeter).",
                        layer_id=layer.id,
                        shape_id=leaf.id,
                        location=first_point or center,
                    )
                )

    # 5. Global duplicate_line & overlapping_path checks using spatial hash grid
    if all_segments:
        tol_pad = max(dup_tolerance, overlap_tolerance, 1.0)
        cell_size = max(24.0, tol_pad * 16.0)
        grid: dict[tuple[int, int], list[int]] = defaultdict(list)

        for idx, seg in enumerate(all_segments):
            min_x = min(seg.p1[0], seg.p2[0]) - tol_pad
            max_x = max(seg.p1[0], seg.p2[0]) + tol_pad
            min_y = min(seg.p1[1], seg.p2[1]) - tol_pad
            max_y = max(seg.p1[1], seg.p2[1]) + tol_pad
            gx0 = int(math.floor(min_x / cell_size))
            gx1 = int(math.floor(max_x / cell_size))
            gy0 = int(math.floor(min_y / cell_size))
            gy1 = int(math.floor(max_y / cell_size))
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    grid[(gx, gy)].append(idx)

        checked_pairs: set[tuple[int, int]] = set()
        for bucket in grid.values():
            if len(bucket) < 2:
                continue
            for bi in range(len(bucket)):
                i = bucket[bi]
                sa = all_segments[i]
                for bj in range(bi + 1, len(bucket)):
                    j = bucket[bj]
                    pair = (i, j) if i < j else (j, i)
                    if pair in checked_pairs:
                        continue
                    checked_pairs.add(pair)

                    sb = all_segments[j]
                    # Skip adjacent or geodesically close segments in the same subpath
                    if sa.subpath_key == sb.subpath_key:
                        diff = abs(sa.seg_index - sb.seg_index)
                        if diff <= 1:
                            continue
                        if sa.subpath_closed and diff == sa.subpath_len - 1:
                            continue
                        geo = abs(sa.cum_len - sb.cum_len)
                        if sa.subpath_closed and sa.subpath_total_len > EPS:
                            geo = min(geo, sa.subpath_total_len - geo)
                        if geo <= max(dup_tolerance, overlap_tolerance) * 2.5:
                            continue

                    if _is_duplicate_segment(sa.p1, sa.p2, sb.p1, sb.p2, dup_tolerance):
                        mid = ((sa.p1[0] + sa.p2[0]) * 0.5, (sa.p1[1] + sa.p2[1]) * 0.5)
                        report.issues.append(
                            LaserIssue(
                                severity="error",
                                code="duplicate_line",
                                message="Duplicate line segment detected (laser would double-cut).",
                                layer_id=sb.layer_id,
                                shape_id=sb.shape_id,
                                location=mid,
                                highlight_segments=[(sa.p1, sa.p2)],
                            )
                        )
                    else:
                        ov = _collinear_overlap(sa.p1, sa.p2, sb.p1, sb.p2, overlap_tolerance)
                        if ov is not None:
                            mid = ((ov[0][0] + ov[1][0]) * 0.5, (ov[0][1] + ov[1][1]) * 0.5)
                            report.issues.append(
                                LaserIssue(
                                    severity="error",
                                    code="overlapping_path",
                                    message="Collinear overlapping path segments detected.",
                                    layer_id=sb.layer_id,
                                    shape_id=sb.shape_id,
                                    location=mid,
                                    highlight_segments=[ov],
                                )
                            )

    # 6. Summary info for closed paths
    if report.closed_paths > 0:
        report.issues.append(
            LaserIssue(
                severity="info",
                code="closed_path",
                message=f"{report.closed_paths} closed path(s) ready for laser cutting.",
                layer_id=layers[0].id if layers else "",
                shape_id="",
                location=None,
            )
        )

    # 7. Estimated laser execution time (96 DPI default, 15 mm/s cut, 200 mm/s travel)
    px_per_mm = 96.0 / 25.4
    cut_mm = report.cut_length_px / px_per_mm
    travel_mm = report.travel_length_px / px_per_mm
    report.estimated_seconds = round(cut_mm / 15.0 + travel_mm / 200.0, 2)

    # 8. Counts by issue code
    counts: dict[str, int] = {}
    for issue in report.issues:
        counts[issue.code] = counts.get(issue.code, 0) + 1
    if report.closed_paths > 0:
        counts["closed_path"] = report.closed_paths
    report.counts_by_code = counts

    return report
