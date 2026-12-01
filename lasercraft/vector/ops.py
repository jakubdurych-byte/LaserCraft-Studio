"""Vector node editing, shape arrangement, boolean operations, and path cleanup."""

from __future__ import annotations

import math
from typing import Iterable

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QPainterPath

from lasercraft.vector.model import (
    EPS,
    Node,
    PathShape,
    Shape,
    SubPath,
    qpath_to_subpaths,
    rotation,
    scaling,
    shapes_bounds,
    translate_shape,
)


# ----------------------------------------------------------------------------
# Node editing operations (document space)
# ----------------------------------------------------------------------------
def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def insert_node_on_segment(shape: PathShape, sp_idx: int, seg_idx: int, t: float = 0.5) -> int:
    """Insert a node on segment ``seg_idx`` of subpath ``sp_idx`` at parameter ``t`` (0..1).

    Uses exact de Casteljau cubic subdivision so the curve geometry is preserved.
    Returns the index of the newly inserted node.
    """
    shape.bake_transform()
    if not (0 <= sp_idx < len(shape.subpaths)):
        raise IndexError("sp_idx out of range")
    sp = shape.subpaths[sp_idx]
    n = len(sp.nodes)
    max_seg = n if sp.closed else n - 1
    if n < 2 or not (0 <= seg_idx < max_seg):
        raise IndexError("seg_idx out of range")

    t = max(0.0, min(1.0, float(t)))
    a = sp.nodes[seg_idx]
    b = sp.nodes[(seg_idx + 1) % n]

    if a.has_out or b.has_in:
        # Cubic Bezier P0=a, P1=a.out, P2=b.in, P3=b
        p0x, p0y = a.x, a.y
        p1x, p1y = a.out_x, a.out_y
        p2x, p2y = b.in_x, b.in_y
        p3x, p3y = b.x, b.y

        # Level 1
        q0x, q0y = _lerp(p0x, p1x, t), _lerp(p0y, p1y, t)
        q1x, q1y = _lerp(p1x, p2x, t), _lerp(p1y, p2y, t)
        q2x, q2y = _lerp(p2x, p3x, t), _lerp(p2y, p3y, t)

        # Level 2
        r0x, r0y = _lerp(q0x, q1x, t), _lerp(q0y, q1y, t)
        r1x, r1y = _lerp(q1x, q2x, t), _lerp(q1y, q2y, t)

        # Level 3 (point on curve)
        sx, sy = _lerp(r0x, r1x, t), _lerp(r0y, r1y, t)

        a.out_x, a.out_y = q0x, q0y
        b.in_x, b.in_y = q2x, q2y
        new_node = Node(sx, sy, r0x, r0y, r1x, r1y, kind="smooth")
    else:
        sx = _lerp(a.x, b.x, t)
        sy = _lerp(a.y, b.y, t)
        new_node = Node(sx, sy, kind="corner")

    insert_at = seg_idx + 1
    sp.nodes.insert(insert_at, new_node)
    return insert_at


def delete_node(shape: PathShape, sp_idx: int, node_idx: int) -> None:
    """Delete node ``node_idx`` from subpath ``sp_idx``."""
    shape.bake_transform()
    if not (0 <= sp_idx < len(shape.subpaths)):
        return
    sp = shape.subpaths[sp_idx]
    if not (0 <= node_idx < len(sp.nodes)):
        return
    sp.nodes.pop(node_idx)
    if len(sp.nodes) < 2:
        shape.subpaths.pop(sp_idx)
    elif len(sp.nodes) == 2 and sp.closed:
        if not any(nd.has_in or nd.has_out for nd in sp.nodes):
            sp.closed = False


def convert_node_kind(shape: PathShape, sp_idx: int, node_idx: int, kind: str) -> None:
    """Convert a node to ``'corner'``, ``'smooth'``, or ``'symmetric'`` and adjust handles."""
    shape.bake_transform()
    if kind not in ("corner", "smooth", "symmetric"):
        raise ValueError(f"Unsupported node kind: {kind}")
    if not (0 <= sp_idx < len(shape.subpaths)):
        return
    sp = shape.subpaths[sp_idx]
    n = len(sp.nodes)
    if not (0 <= node_idx < n):
        return

    node = sp.nodes[node_idx]
    node.kind = kind
    if kind == "corner":
        return

    # Compute desired tangent direction
    in_dx, in_dy = node.in_x - node.x, node.in_y - node.y
    out_dx, out_dy = node.out_x - node.x, node.out_y - node.y
    in_len = math.hypot(in_dx, in_dy)
    out_len = math.hypot(out_dx, out_dy)

    prev_node = sp.nodes[node_idx - 1] if (node_idx > 0 or sp.closed) else None
    next_node = sp.nodes[(node_idx + 1) % n] if (node_idx < n - 1 or sp.closed) else None

    if in_len > EPS and out_len > EPS:
        # Average outgoing tangent from (-in) and (+out)
        tx = (out_dx / out_len) - (in_dx / in_len)
        ty = (out_dy / out_len) - (in_dy / in_len)
        mag = math.hypot(tx, ty)
        if mag < EPS:
            tx, ty = out_dx / out_len, out_dy / out_len
        else:
            tx, ty = tx / mag, ty / mag
    elif out_len > EPS:
        tx, ty = out_dx / out_len, out_dy / out_len
        if in_len <= EPS and prev_node is not None:
            in_len = out_len if kind == "symmetric" else math.hypot(prev_node.x - node.x, prev_node.y - node.y) * 0.25
    elif in_len > EPS:
        tx, ty = -in_dx / in_len, -in_dy / in_len
        if out_len <= EPS and next_node is not None:
            out_len = in_len if kind == "symmetric" else math.hypot(next_node.x - node.x, next_node.y - node.y) * 0.25
    else:
        # Synthesize smooth handles from neighboring nodes
        if prev_node is not None and next_node is not None:
            tx = next_node.x - prev_node.x
            ty = next_node.y - prev_node.y
            mag = math.hypot(tx, ty)
            if mag < EPS:
                return
            tx, ty = tx / mag, ty / mag
            in_len = math.hypot(prev_node.x - node.x, prev_node.y - node.y) * 0.25
            out_len = math.hypot(next_node.x - node.x, next_node.y - node.y) * 0.25
        elif next_node is not None:
            dx, dy = next_node.x - node.x, next_node.y - node.y
            mag = math.hypot(dx, dy)
            if mag < EPS:
                return
            tx, ty = dx / mag, dy / mag
            in_len = out_len = mag * 0.25
        elif prev_node is not None:
            dx, dy = node.x - prev_node.x, node.y - prev_node.y
            mag = math.hypot(dx, dy)
            if mag < EPS:
                return
            tx, ty = dx / mag, dy / mag
            in_len = out_len = mag * 0.25
        else:
            return

    if kind == "symmetric":
        avg = 0.5 * (in_len + out_len)
        in_len = out_len = avg

    node.in_x = node.x - tx * in_len
    node.in_y = node.y - ty * in_len
    node.out_x = node.x + tx * out_len
    node.out_y = node.y + ty * out_len


def _reverse_subpath(sp: SubPath) -> SubPath:
    rev_nodes: list[Node] = []
    for nd in reversed(sp.nodes):
        rev_nodes.append(Node(nd.x, nd.y, nd.out_x, nd.out_y, nd.in_x, nd.in_y, nd.kind))
    return SubPath(rev_nodes, sp.closed)


def reverse_path(shape: PathShape) -> PathShape:
    """Return a copy of ``shape`` with every subpath's direction reversed."""
    dup = shape.to_path_shape()
    dup.subpaths = [_reverse_subpath(sp) for sp in dup.subpaths]
    return dup


def join_path_shapes(shapes: list[PathShape], tolerance: float = 0.0) -> PathShape | None:
    """Join multiple PathShapes into a single PathShape, connecting nearest open endpoints.

    If ``tolerance > 0``, only open subpaths whose endpoints are within ``tolerance``
    pixels are merged; if ``tolerance <= 0``, all open subpaths are chained greedily
    by nearest endpoint.
    """
    if not shapes:
        return None
    base = shapes[0].to_path_shape()
    all_sps: list[SubPath] = []
    for sh in shapes:
        ps = sh.to_path_shape()
        all_sps.extend(ps.subpaths)
    if not all_sps:
        return base

    combined = PathShape(style=base.style.copy(), name=base.name, subpaths=all_sps)
    # Greedily merge closest open subpath pairs
    while True:
        open_indices = [i for i, sp in enumerate(combined.subpaths) if not sp.closed and len(sp.nodes) >= 2]
        if len(open_indices) < 2:
            break
        best_dist = float("inf")
        best_pair: tuple[int, bool, int, bool] | None = None
        for idx_a_pos, ia in enumerate(open_indices):
            spa = combined.subpaths[ia]
            a_pts = ((False, spa.nodes[0]), (True, spa.nodes[-1]))
            for ib in open_indices[idx_a_pos + 1 :]:
                spb = combined.subpaths[ib]
                b_pts = ((False, spb.nodes[0]), (True, spb.nodes[-1]))
                for end_a, na in a_pts:
                    for end_b, nb in b_pts:
                        d = math.hypot(na.x - nb.x, na.y - nb.y)
                        if d < best_dist:
                            best_dist = d
                            best_pair = (ia, end_a, ib, end_b)
        if best_pair is None or (tolerance > 0 and best_dist > tolerance):
            break
        join_subpaths(combined, *best_pair)
    return combined


def join_subpaths(shape: PathShape, sp_a: int, end_a: bool, sp_b: int, end_b: bool) -> None:
    """Join two open subpaths at their specified endpoints (``end=True`` means last node, ``False`` means first).

    If ``sp_a == sp_b``, closes that subpath.
    """
    shape.bake_transform()
    if not (0 <= sp_a < len(shape.subpaths) and 0 <= sp_b < len(shape.subpaths)):
        return
    if sp_a == sp_b:
        sp = shape.subpaths[sp_a]
        if len(sp.nodes) > 2:
            first, last = sp.nodes[0], sp.nodes[-1]
            if math.hypot(first.x - last.x, first.y - last.y) < 1e-3:
                if last.has_in:
                    first.in_x = first.x + (last.in_x - last.x)
                    first.in_y = first.y + (last.in_y - last.y)
                sp.nodes.pop()
        sp.closed = True
        return

    a = shape.subpaths[sp_a]
    b = shape.subpaths[sp_b]
    if a.closed or b.closed:
        return

    # Orient a so the joining endpoint is at the END of a
    a_oriented = a if end_a else _reverse_subpath(a)
    # Orient b so the joining endpoint is at the START of b
    b_oriented = _reverse_subpath(b) if end_b else b

    merged_nodes = list(a_oriented.nodes)
    if merged_nodes and b_oriented.nodes:
        last_a = merged_nodes[-1]
        first_b = b_oriented.nodes[0]
        if math.hypot(last_a.x - first_b.x, last_a.y - first_b.y) < 1e-3:
            if first_b.has_out:
                last_a.out_x = last_a.x + (first_b.out_x - first_b.x)
                last_a.out_y = last_a.y + (first_b.out_y - first_b.y)
            else:
                last_a.out_x, last_a.out_y = last_a.x, last_a.y
            merged_nodes.extend(b_oriented.nodes[1:])
        else:
            last_a.out_x, last_a.out_y = last_a.x, last_a.y
            first_b.in_x, first_b.in_y = first_b.x, first_b.y
            merged_nodes.extend(b_oriented.nodes)
    else:
        merged_nodes.extend(b_oriented.nodes)

    shape.subpaths[sp_a] = SubPath(merged_nodes, closed=False)
    shape.subpaths.pop(sp_b)


def split_subpath_at_node(shape: PathShape, sp_idx: int, node_idx: int) -> None:
    """Split subpath ``sp_idx`` at ``node_idx``.

    A closed subpath is opened at ``node_idx``; an open subpath is split into two subpaths.
    """
    shape.bake_transform()
    if not (0 <= sp_idx < len(shape.subpaths)):
        return
    sp = shape.subpaths[sp_idx]
    n = len(sp.nodes)
    if not (0 <= node_idx < n) or n < 2:
        return

    nd = sp.nodes[node_idx]
    if sp.closed:
        # Reorder so split node is at start and duplicated at end
        start_dup = Node(nd.x, nd.y, nd.x, nd.y, nd.out_x, nd.out_y, "corner")
        end_dup = Node(nd.x, nd.y, nd.in_x, nd.in_y, nd.x, nd.y, "corner")
        reordered = [start_dup] + sp.nodes[node_idx + 1 :] + sp.nodes[:node_idx] + [end_dup]
        shape.subpaths[sp_idx] = SubPath(reordered, closed=False)
    else:
        if node_idx == 0 or node_idx == n - 1:
            return
        left_end = Node(nd.x, nd.y, nd.in_x, nd.in_y, nd.x, nd.y, "corner")
        right_start = Node(nd.x, nd.y, nd.x, nd.y, nd.out_x, nd.out_y, "corner")
        sp_left = SubPath(sp.nodes[:node_idx] + [left_end], closed=False)
        sp_right = SubPath([right_start] + sp.nodes[node_idx + 1 :], closed=False)
        shape.subpaths[sp_idx : sp_idx + 1] = [sp_left, sp_right]


def close_open_subpaths(shape: PathShape, tolerance: float = 2.0) -> int:
    """Close open subpaths whose start and end nodes are within ``tolerance`` pixels."""
    shape.bake_transform()
    closed_count = 0
    for sp in shape.subpaths:
        if sp.closed or len(sp.nodes) < 3:
            continue
        first, last = sp.nodes[0], sp.nodes[-1]
        if math.hypot(first.x - last.x, first.y - last.y) <= tolerance:
            if last.has_in:
                first.in_x = last.in_x - last.x + first.x
                first.in_y = last.in_y - last.y + first.y
            sp.nodes.pop()
            sp.closed = True
            closed_count += 1
    return closed_count


# ----------------------------------------------------------------------------
# Shape arrangement & transforms
# ----------------------------------------------------------------------------
def align_shapes(shapes: list[Shape], mode: str, reference_rect: QRectF | None = None) -> None:
    """Align shapes relative to ``reference_rect`` or their combined bounding box.

    ``mode`` must be one of ``left``, ``hcenter``, ``right``, ``top``, ``vcenter``, ``bottom``.
    """
    if not shapes:
        return
    ref = reference_rect if reference_rect is not None else shapes_bounds(shapes)
    if ref is None:
        return
    for sh in shapes:
        b = sh.bounds()
        dx = dy = 0.0
        if mode == "left":
            dx = ref.left() - b.left()
        elif mode == "hcenter":
            dx = ref.center().x() - b.center().x()
        elif mode == "right":
            dx = ref.right() - b.right()
        elif mode == "top":
            dy = ref.top() - b.top()
        elif mode == "vcenter":
            dy = ref.center().y() - b.center().y()
        elif mode == "bottom":
            dy = ref.bottom() - b.bottom()
        else:
            raise ValueError(f"Unknown align mode: {mode}")
        if abs(dx) > EPS or abs(dy) > EPS:
            translate_shape(sh, dx, dy)


def distribute_shapes(shapes: list[Shape], axis: str) -> None:
    """Evenly distribute 3+ shapes along ``'h'`` (horizontal) or ``'v'`` (vertical) axis."""
    if len(shapes) < 3:
        return
    if axis not in ("h", "v"):
        raise ValueError(f"Unknown distribute axis: {axis}")
    items = [(sh, sh.bounds()) for sh in shapes]
    if axis == "h":
        items.sort(key=lambda it: it[1].center().x())
        first_c = items[0][1].center().x()
        last_c = items[-1][1].center().x()
        step = (last_c - first_c) / (len(items) - 1)
        for i, (sh, b) in enumerate(items[1:-1], start=1):
            target = first_c + step * i
            translate_shape(sh, target - b.center().x(), 0.0)
    else:
        items.sort(key=lambda it: it[1].center().y())
        first_c = items[0][1].center().y()
        last_c = items[-1][1].center().y()
        step = (last_c - first_c) / (len(items) - 1)
        for i, (sh, b) in enumerate(items[1:-1], start=1):
            target = first_c + step * i
            translate_shape(sh, 0.0, target - b.center().y())


def mirror_shapes(shapes: list[Shape], horizontal: bool = True) -> None:
    """Mirror shapes horizontally or vertically around their combined center."""
    ref = shapes_bounds(shapes)
    if ref is None:
        return
    c = ref.center()
    mat = scaling(-1.0 if horizontal else 1.0, 1.0 if horizontal else -1.0, c.x(), c.y())
    for sh in shapes:
        sh.apply_matrix(mat)


def rotate_shapes(shapes: list[Shape], angle_deg: float) -> None:
    """Rotate shapes by ``angle_deg`` degrees around their combined center."""
    ref = shapes_bounds(shapes)
    if ref is None or abs(angle_deg) < EPS:
        return
    c = ref.center()
    mat = rotation(angle_deg, c.x(), c.y())
    for sh in shapes:
        sh.apply_matrix(mat)


def scale_shapes(shapes: list[Shape], sx: float, sy: float) -> None:
    """Scale shapes by ``(sx, sy)`` around their combined center."""
    ref = shapes_bounds(shapes)
    if ref is None:
        return
    c = ref.center()
    mat = scaling(sx, sy, c.x(), c.y())
    for sh in shapes:
        sh.apply_matrix(mat)


def boolean_op(shapes: list[Shape], op: str) -> PathShape | None:
    """Perform a boolean operation (``union``, ``subtract``, ``intersect``, ``xor``) on shapes."""
    if not shapes:
        return None
    if op not in ("union", "subtract", "intersect", "xor"):
        raise ValueError(f"Unsupported boolean op: {op}")

    acc = QPainterPath(shapes[0].path())
    for sh in shapes[1:]:
        nxt = sh.path()
        if op == "union":
            acc = acc.united(nxt)
        elif op == "subtract":
            acc = acc.subtracted(nxt)
        elif op == "intersect":
            acc = acc.intersected(nxt)
        elif op == "xor":
            u = acc.united(nxt)
            i = acc.intersected(nxt)
            acc = u.subtracted(i)

    sps = qpath_to_subpaths(acc)
    if not sps:
        return None
    st = shapes[0].style.copy()
    st.fill_rule = "evenodd" if acc.fillRule() == Qt.FillRule.OddEvenFill else "nonzero"
    return PathShape(
        style=st,
        name=f"{op.capitalize()} Path",
        subpaths=sps,
    )


# ----------------------------------------------------------------------------
# Path cleanup, simplification & smoothing
# ----------------------------------------------------------------------------
def _point_line_dist(pt: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    if l2 < EPS:
        return math.hypot(pt[0] - a[0], pt[1] - a[1])
    t = max(0.0, min(1.0, ((pt[0] - a[0]) * dx + (pt[1] - a[1]) * dy) / l2))
    proj_x = a[0] + t * dx
    proj_y = a[1] + t * dy
    return math.hypot(pt[0] - proj_x, pt[1] - proj_y)


def _rdp(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    """Iterative Ramer-Douglas-Peucker polyline simplification."""
    n = len(pts)
    if n <= 2 or eps <= 0:
        return list(pts)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i0, i1 = stack.pop()
        if i1 - i0 <= 1:
            continue
        max_d = -1.0
        idx = i0
        a, b = pts[i0], pts[i1]
        for i in range(i0 + 1, i1):
            d = _point_line_dist(pts[i], a, b)
            if d > max_d:
                max_d = d
                idx = i
        if max_d > eps:
            keep[idx] = True
            stack.append((i0, idx))
            stack.append((idx, i1))
    return [p for p, k in zip(pts, keep) if k]


def _sample_subpath(sp: SubPath, steps_per_curve: int = 8) -> tuple[list[tuple[float, float]], bool]:
    """Sample a SubPath into polyline points; returns ``(points, had_curves)``."""
    pts: list[tuple[float, float]] = []
    had_curves = False
    if not sp.nodes:
        return pts, False
    pts.append((sp.nodes[0].x, sp.nodes[0].y))
    for a, b in sp.segments():
        if a.has_out or b.has_in:
            had_curves = True
            for k in range(1, steps_per_curve + 1):
                t = k / steps_per_curve
                u = 1.0 - t
                x = (
                    u * u * u * a.x
                    + 3 * u * u * t * a.out_x
                    + 3 * u * t * t * b.in_x
                    + t * t * t * b.x
                )
                y = (
                    u * u * u * a.y
                    + 3 * u * u * t * a.out_y
                    + 3 * u * t * t * b.in_y
                    + t * t * t * b.y
                )
                pts.append((x, y))
        else:
            pts.append((b.x, b.y))
    if sp.closed and len(pts) > 1:
        pts.pop()
    return pts, had_curves


def _fit_smooth_handles(nodes: list[Node], closed: bool, tension: float = 0.25, corner_angle_deg: float = 60.0) -> None:
    """Assign Catmull-Rom-style cubic handles to polyline nodes, preserving sharp corners."""
    n = len(nodes)
    if n < 3:
        return
    cos_thresh = math.cos(math.radians(corner_angle_deg))
    for i, nd in enumerate(nodes):
        if not closed and (i == 0 or i == n - 1):
            continue
        prev_n = nodes[(i - 1) % n]
        next_n = nodes[(i + 1) % n]
        v1x, v1y = nd.x - prev_n.x, nd.y - prev_n.y
        v2x, v2y = next_n.x - nd.x, next_n.y - nd.y
        l1 = math.hypot(v1x, v1y)
        l2 = math.hypot(v2x, v2y)
        if l1 < EPS or l2 < EPS:
            continue
        # Dot product of incoming & outgoing unit vectors: 1 = straight, -1 = hairpin
        dot = (v1x * v2x + v1y * v2y) / (l1 * l2)
        if dot < cos_thresh:
            nd.kind = "corner"
            continue
        tx = (next_n.x - prev_n.x)
        ty = (next_n.y - prev_n.y)
        tm = math.hypot(tx, ty)
        if tm < EPS:
            continue
        tx /= tm
        ty /= tm
        nd.in_x = nd.x - tx * l1 * tension
        nd.in_y = nd.y - ty * l1 * tension
        nd.out_x = nd.x + tx * l2 * tension
        nd.out_y = nd.y + ty * l2 * tension
        nd.kind = "smooth"


def simplify_path(
    shape: PathShape,
    tolerance: float = 1.0,
    fit_curves: bool = True,
    force_fit: bool = False,
    corner_angle_deg: float = 60.0,
) -> PathShape:
    """Simplify a :class:`PathShape` using Ramer-Douglas-Peucker and optional smooth cubic fitting."""
    dup = shape.to_path_shape()
    if tolerance <= 0:
        return dup
    new_sps: list[SubPath] = []
    for sp in dup.subpaths:
        if len(sp.nodes) < 2:
            continue
        pts, had_curves = _sample_subpath(sp, steps_per_curve=8 if tolerance < 2.0 else 6)
        if len(pts) < 2:
            continue
        if sp.closed:
            # Close the ring for RDP then drop duplicate end
            simp = _rdp(pts + [pts[0]], tolerance)
            if len(simp) > 1 and math.hypot(simp[0][0] - simp[-1][0], simp[0][1] - simp[-1][1]) < EPS:
                simp.pop()
            if len(simp) < 3:
                simp = pts[:3] if len(pts) >= 3 else pts
        else:
            simp = _rdp(pts, tolerance)
        nodes = [Node(x, y) for x, y in simp]
        if fit_curves and (had_curves or force_fit) and len(nodes) >= 3:
            _fit_smooth_handles(nodes, sp.closed, corner_angle_deg=corner_angle_deg)
        new_sps.append(SubPath(nodes, sp.closed))
    dup.subpaths = new_sps
    return dup


def smooth_path(shape: PathShape, iterations: int = 1, factor: float = 0.25) -> PathShape:
    """Smooth a :class:`PathShape` using Chaikin corner-cutting and handle smoothing."""
    dup = shape.to_path_shape()
    f = max(0.05, min(0.45, float(factor)))
    iters = max(0, int(iterations))
    new_sps: list[SubPath] = []
    for sp in dup.subpaths:
        if len(sp.nodes) < 3:
            new_sps.append(sp)
            continue
        pts = [(nd.x, nd.y) for nd in sp.nodes]
        for _ in range(iters):
            nxt: list[tuple[float, float]] = []
            m = len(pts)
            if sp.closed:
                for i in range(m):
                    p0 = pts[i]
                    p1 = pts[(i + 1) % m]
                    nxt.append((_lerp(p0[0], p1[0], f), _lerp(p0[1], p1[1], f)))
                    nxt.append((_lerp(p0[0], p1[0], 1.0 - f), _lerp(p0[1], p1[1], 1.0 - f)))
            else:
                nxt.append(pts[0])
                for i in range(m - 1):
                    p0 = pts[i]
                    p1 = pts[i + 1]
                    nxt.append((_lerp(p0[0], p1[0], f), _lerp(p0[1], p1[1], f)))
                    nxt.append((_lerp(p0[0], p1[0], 1.0 - f), _lerp(p0[1], p1[1], 1.0 - f)))
                nxt.append(pts[-1])
            pts = nxt
        nodes = [Node(x, y) for x, y in pts]
        _fit_smooth_handles(nodes, sp.closed, tension=f, corner_angle_deg=110.0)
        new_sps.append(SubPath(nodes, sp.closed))
    dup.subpaths = new_sps
    return dup


def remove_duplicate_points(shape: PathShape, eps: float = 0.25) -> int:
    """Remove consecutive near-duplicate nodes from ``shape`` in-place. Returns count removed."""
    shape.bake_transform()
    removed = 0
    kept_sps: list[SubPath] = []
    for sp in shape.subpaths:
        if not sp.nodes:
            continue
        out: list[Node] = [sp.nodes[0]]
        for nd in sp.nodes[1:]:
            prev = out[-1]
            if math.hypot(nd.x - prev.x, nd.y - prev.y) <= eps:
                if nd.has_out:
                    prev.out_x = prev.x + (nd.out_x - nd.x)
                    prev.out_y = prev.y + (nd.out_y - nd.y)
                else:
                    prev.out_x, prev.out_y = prev.x, prev.y
                removed += 1
            else:
                out.append(nd)
        if sp.closed and len(out) > 2:
            if math.hypot(out[0].x - out[-1].x, out[0].y - out[-1].y) <= eps:
                if out[-1].has_in:
                    out[0].in_x = out[0].x + (out[-1].in_x - out[-1].x)
                    out[0].in_y = out[0].y + (out[-1].in_y - out[-1].y)
                else:
                    out[0].in_x, out[0].in_y = out[0].x, out[0].y
                out.pop()
                removed += 1
        if len(out) >= 2:
            kept_sps.append(SubPath(out, sp.closed))
        else:
            removed += len(out)
    shape.subpaths = kept_sps
    return removed


def _subpath_area_and_length(sp: SubPath) -> tuple[float, float]:
    """Approximate signed area (magnitude) and perimeter length of a subpath."""
    if len(sp.nodes) < 2:
        return 0.0, 0.0
    area = 0.0
    length = 0.0
    for a, b in sp.segments():
        length += math.hypot(b.x - a.x, b.y - a.y)
        area += a.x * b.y - b.x * a.y
    return abs(area) * 0.5, length


def cleanup_shapes(
    shapes: list[Shape],
    min_area: float = 4.0,
    simplify_tol: float = 0.8,
    close_tol: float = 1.5,
    remove_dups: bool = True,
) -> tuple[list[Shape], dict[str, int]]:
    """Clean up a list of shapes: drop tiny speckles, remove duplicate nodes, close gaps, simplify."""
    nodes_before = sum(sh.node_count() for sh in shapes)
    removed_shapes = 0
    removed_points = 0
    closed_subpaths = 0
    cleaned: list[Shape] = []

    for sh in shapes:
        if isinstance(sh, PathShape):
            ps = sh.to_path_shape()
            if remove_dups:
                removed_points += remove_duplicate_points(ps, eps=0.25)
            if close_tol > 0:
                closed_subpaths += close_open_subpaths(ps, tolerance=close_tol)
            if simplify_tol > 0:
                ps = simplify_path(ps, tolerance=simplify_tol)

            # Filter out tiny subpaths
            kept_sps: list[SubPath] = []
            for sp in ps.subpaths:
                area, length = _subpath_area_and_length(sp)
                if sp.closed:
                    if area >= min_area or length >= math.sqrt(max(min_area, 1.0)) * 4.0:
                        kept_sps.append(sp)
                else:
                    if length >= max(2.0, math.sqrt(max(min_area, 1.0))):
                        kept_sps.append(sp)
            if not kept_sps:
                removed_shapes += 1
                continue
            ps.subpaths = kept_sps
            cleaned.append(ps)
        else:
            b = sh.bounds()
            if b.width() * b.height() < min_area and max(b.width(), b.height()) < 2.0:
                removed_shapes += 1
                continue
            cleaned.append(sh.clone())

    nodes_after = sum(sh.node_count() for sh in cleaned)
    stats = {
        "removed_shapes": removed_shapes,
        "removed_points": removed_points,
        "closed_subpaths": closed_subpaths,
        "nodes_before": nodes_before,
        "nodes_after": nodes_after,
    }
    return cleaned, stats
