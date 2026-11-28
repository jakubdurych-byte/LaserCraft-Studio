"""Editable vector shape model.

Coordinates are document pixels. Every shape has a local geometry plus an affine
``transform`` (SVG matrix ``(a, b, c, d, e, f)``: ``x' = a*x + c*y + e``,
``y' = b*x + d*y + f``). Geometry is exposed as :class:`QPainterPath` objects, which
gives us robust rendering, bounding boxes, hit testing and boolean operations.

Bezier paths are stored as :class:`SubPath` lists of :class:`Node` objects. Each node
stores *absolute* positions of its incoming and outgoing handles; a handle equal to the
node position means "no handle" (straight segment).
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field, fields
from typing import Any, Iterable

from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QFont, QPainterPath, QPainterPathStroker, QTransform

from lasercraft.core.document import new_id

Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
EPS = 1e-6


# ----------------------------------------------------------------------------
# Matrix helpers
# ----------------------------------------------------------------------------
def to_qtransform(m: Matrix) -> QTransform:
    a, b, c, d, e, f = m
    return QTransform(a, b, c, d, e, f)


def from_qtransform(t: QTransform) -> Matrix:
    return (t.m11(), t.m12(), t.m21(), t.m22(), t.dx(), t.dy())


def then(first: Matrix, second: Matrix) -> Matrix:
    """Matrix that applies ``first`` and then ``second``."""
    return from_qtransform(to_qtransform(first) * to_qtransform(second))


def is_identity(m: Matrix) -> bool:
    return all(abs(x - y) < EPS for x, y in zip(m, IDENTITY))


def translation(dx: float, dy: float) -> Matrix:
    return (1.0, 0.0, 0.0, 1.0, float(dx), float(dy))


def scaling(sx: float, sy: float, cx: float = 0.0, cy: float = 0.0) -> Matrix:
    return then(then(translation(-cx, -cy), (sx, 0.0, 0.0, sy, 0.0, 0.0)), translation(cx, cy))


def rotation(deg: float, cx: float = 0.0, cy: float = 0.0) -> Matrix:
    r = math.radians(deg)
    co, si = math.cos(r), math.sin(r)
    return then(then(translation(-cx, -cy), (co, si, -si, co, 0.0, 0.0)), translation(cx, cy))


# ----------------------------------------------------------------------------
# Paint & style
# ----------------------------------------------------------------------------
@dataclass
class GradientStop:
    offset: float
    color: str  # "#RRGGBB"
    opacity: float = 1.0


@dataclass
class Gradient:
    """Gradient paint. Coordinates are fractions of the shape bounding box (0..1)."""

    kind: str = "linear"  # "linear" | "radial"
    stops: list[GradientStop] = field(
        default_factory=lambda: [GradientStop(0.0, "#FFFFFF"), GradientStop(1.0, "#000000")]
    )
    x1: float = 0.0  # linear start / radial center x
    y1: float = 0.0  # linear start / radial center y
    x2: float = 1.0  # linear end x
    y2: float = 0.0  # linear end y
    r: float = 0.5  # radial radius


Paint = Any  # str ("#RRGGBB") | Gradient | None


@dataclass
class Style:
    fill: Paint = "#000000"
    stroke: Paint = None
    stroke_width: float = 1.0
    fill_opacity: float = 1.0
    stroke_opacity: float = 1.0
    opacity: float = 1.0
    line_cap: str = "round"  # butt | round | square
    line_join: str = "round"  # miter | round | bevel
    miter_limit: float = 4.0
    dash: list[float] | None = None
    fill_rule: str = "nonzero"  # nonzero | evenodd
    non_scaling_stroke: bool = False

    def copy(self) -> "Style":
        return copy.deepcopy(self)


# ----------------------------------------------------------------------------
# Bezier geometry
# ----------------------------------------------------------------------------
@dataclass
class Node:
    x: float
    y: float
    in_x: float | None = None
    in_y: float | None = None
    out_x: float | None = None
    out_y: float | None = None
    kind: str = "corner"  # corner | smooth | symmetric

    def __post_init__(self) -> None:
        if self.in_x is None:
            self.in_x = self.x
        if self.in_y is None:
            self.in_y = self.y
        if self.out_x is None:
            self.out_x = self.x
        if self.out_y is None:
            self.out_y = self.y

    @property
    def has_in(self) -> bool:
        return abs(self.in_x - self.x) > EPS or abs(self.in_y - self.y) > EPS

    @property
    def has_out(self) -> bool:
        return abs(self.out_x - self.x) > EPS or abs(self.out_y - self.y) > EPS

    def move_by(self, dx: float, dy: float) -> None:
        self.x += dx
        self.y += dy
        self.in_x += dx
        self.in_y += dy
        self.out_x += dx
        self.out_y += dy

    def transformed(self, t: QTransform) -> "Node":
        p = t.map(QPointF(self.x, self.y))
        i = t.map(QPointF(self.in_x, self.in_y))
        o = t.map(QPointF(self.out_x, self.out_y))
        return Node(p.x(), p.y(), i.x(), i.y(), o.x(), o.y(), self.kind)


@dataclass
class SubPath:
    nodes: list[Node] = field(default_factory=list)
    closed: bool = False

    def segments(self) -> Iterable[tuple[Node, Node]]:
        n = len(self.nodes)
        for i in range(n - 1):
            yield self.nodes[i], self.nodes[i + 1]
        if self.closed and (n > 1 or (n == 1 and (self.nodes[0].has_out or self.nodes[0].has_in))):
            yield self.nodes[-1], self.nodes[0]


def subpaths_to_qpath(subpaths: list[SubPath], fill_rule: str = "nonzero") -> QPainterPath:
    from PyQt6.QtCore import Qt

    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill if fill_rule == "evenodd" else Qt.FillRule.WindingFill)
    for sp in subpaths:
        if not sp.nodes:
            continue
        first = sp.nodes[0]
        path.moveTo(first.x, first.y)
        for a, b in sp.segments():
            if a.has_out or b.has_in:
                path.cubicTo(a.out_x, a.out_y, b.in_x, b.in_y, b.x, b.y)
            else:
                path.lineTo(b.x, b.y)
        if sp.closed:
            path.closeSubpath()
    return path


def qpath_to_subpaths(path: QPainterPath, close_tolerance: float = 1e-3) -> list[SubPath]:
    """Convert a QPainterPath into editable sub-paths (detects closed loops)."""
    result: list[SubPath] = []
    current: SubPath | None = None
    i = 0
    count = path.elementCount()
    while i < count:
        el = path.elementAt(i)
        if el.isMoveTo():
            current = SubPath([Node(el.x, el.y)])
            result.append(current)
            i += 1
        elif el.isLineTo():
            if current is None:
                current = SubPath([Node(el.x, el.y)])
                result.append(current)
            else:
                current.nodes.append(Node(el.x, el.y))
            i += 1
        elif el.isCurveTo():
            c1 = el
            c2 = path.elementAt(i + 1)
            end = path.elementAt(i + 2)
            if current is None:
                current = SubPath([Node(c1.x, c1.y)])
                result.append(current)
            prev = current.nodes[-1]
            prev.out_x, prev.out_y = c1.x, c1.y
            current.nodes.append(Node(end.x, end.y, c2.x, c2.y))
            i += 3
        else:
            i += 1
    for sp in result:
        if len(sp.nodes) > 2:
            first, last = sp.nodes[0], sp.nodes[-1]
            if abs(first.x - last.x) <= close_tolerance and abs(first.y - last.y) <= close_tolerance:
                first.in_x, first.in_y = last.in_x - last.x + first.x, last.in_y - last.y + first.y
                sp.nodes.pop()
                sp.closed = True
    return [sp for sp in result if sp.nodes]


def path_from_points(points: Iterable[tuple[float, float]], closed: bool = False) -> SubPath:
    return SubPath([Node(float(x), float(y)) for x, y in points], closed)


def _scale_style_for_matrix(style: Style, m: Matrix) -> None:
    if style.non_scaling_stroke or is_identity(m):
        return
    a, b, c, d = m[:4]
    scale = math.sqrt(abs(a * d - b * c))
    if scale > EPS and abs(scale - 1.0) > EPS:
        style.stroke_width *= scale
        if style.dash:
            style.dash = [v * scale for v in style.dash]


# ----------------------------------------------------------------------------
# Shapes
# ----------------------------------------------------------------------------
@dataclass(eq=False)
class Shape:
    style: Style = field(default_factory=Style)
    transform: Matrix = IDENTITY
    name: str = ""
    visible: bool = True
    locked: bool = False
    meta: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=new_id)

    kind = "shape"
    label = "Shape"

    # --- geometry ---------------------------------------------------------
    def local_path(self) -> QPainterPath:
        raise NotImplementedError

    def qtransform(self) -> QTransform:
        return to_qtransform(self.transform)

    def path(self) -> QPainterPath:
        """Geometry in document coordinates."""
        p = self.local_path()
        if is_identity(self.transform):
            return p
        return self.qtransform().map(p)

    def bounds(self) -> QRectF:
        return self.path().boundingRect()

    def visual_bounds(self) -> QRectF:
        r = self.bounds()
        if self.style.stroke is not None and self.style.stroke_width > 0:
            hw = self.style.stroke_width / 2.0
            r = r.adjusted(-hw, -hw, hw, hw)
        return r

    def hit_test(self, x: float, y: float, tolerance: float = 3.0) -> bool:
        pt = QPointF(x, y)
        path = self.path()
        if self.style.fill is not None and path.contains(pt):
            return True
        stroker = QPainterPathStroker()
        width = (self.style.stroke_width if self.style.stroke is not None else 0.0) + 2.0 * tolerance
        stroker.setWidth(max(width, 1.0))
        return stroker.createStroke(path).contains(pt)

    # --- editing ----------------------------------------------------------
    def apply_matrix(self, m: Matrix) -> None:
        """Post-multiply: apply ``m`` after the existing transform (document space)."""
        self.transform = then(self.transform, m)

    def to_path_shape(self) -> "PathShape":
        """Convert to an editable bezier path with the transform baked into the nodes."""
        subs = qpath_to_subpaths(self.path())
        st = self.style.copy()
        _scale_style_for_matrix(st, self.transform)
        return PathShape(
            style=st, name=self.name or self.label, visible=self.visible,
            locked=self.locked, meta=copy.deepcopy(self.meta), subpaths=subs,
        )

    def node_count(self) -> int:
        return sum(len(sp.nodes) for sp in qpath_to_subpaths(self.local_path()))

    def clone(self, fresh_id: bool = False) -> "Shape":
        dup = copy.deepcopy(self)
        if fresh_id:
            dup.id = new_id()
            if isinstance(dup, GroupShape):
                for c in dup.iter_descendants():
                    c.id = new_id()
        return dup

    def display_name(self) -> str:
        return self.name or self.label


@dataclass(eq=False)
class PathShape(Shape):
    subpaths: list[SubPath] = field(default_factory=list)

    kind = "path"
    label = "Path"

    def local_path(self) -> QPainterPath:
        return subpaths_to_qpath(self.subpaths, self.style.fill_rule)

    def bake_transform(self) -> None:
        if is_identity(self.transform):
            return
        t = self.qtransform()
        _scale_style_for_matrix(self.style, self.transform)
        self.subpaths = [SubPath([n.transformed(t) for n in sp.nodes], sp.closed) for sp in self.subpaths]
        self.transform = IDENTITY

    def to_path_shape(self) -> "PathShape":
        dup = self.clone()
        dup.bake_transform()
        return dup  # type: ignore[return-value]

    def node_count(self) -> int:
        return sum(len(sp.nodes) for sp in self.subpaths)

    @property
    def is_closed(self) -> bool:
        return bool(self.subpaths) and all(sp.closed for sp in self.subpaths)


@dataclass(eq=False)
class RectShape(Shape):
    x: float = 0.0
    y: float = 0.0
    w: float = 100.0
    h: float = 100.0
    rx: float = 0.0
    ry: float = 0.0

    kind = "rect"
    label = "Rectangle"

    def local_path(self) -> QPainterPath:
        p = QPainterPath()
        r = QRectF(self.x, self.y, self.w, self.h).normalized()
        if self.rx > 0 or self.ry > 0:
            rx = min(self.rx or self.ry, r.width() / 2)
            ry = min(self.ry or self.rx, r.height() / 2)
            p.addRoundedRect(r, rx, ry)
        else:
            p.addRect(r)
        return p


@dataclass(eq=False)
class EllipseShape(Shape):
    cx: float = 50.0
    cy: float = 50.0
    rx: float = 50.0
    ry: float = 50.0

    kind = "ellipse"
    label = "Ellipse"

    def local_path(self) -> QPainterPath:
        p = QPainterPath()
        p.addEllipse(QPointF(self.cx, self.cy), abs(self.rx), abs(self.ry))
        return p


@dataclass(eq=False)
class PolygonShape(Shape):
    """Regular polygon (parametric)."""

    cx: float = 50.0
    cy: float = 50.0
    radius: float = 50.0
    sides: int = 6
    rotation: float = 0.0  # degrees

    kind = "polygon"
    label = "Polygon"

    def points(self) -> list[tuple[float, float]]:
        n = max(3, int(self.sides))
        a0 = math.radians(self.rotation) - math.pi / 2
        return [
            (self.cx + self.radius * math.cos(a0 + 2 * math.pi * i / n),
             self.cy + self.radius * math.sin(a0 + 2 * math.pi * i / n))
            for i in range(n)
        ]

    def local_path(self) -> QPainterPath:
        return subpaths_to_qpath([path_from_points(self.points(), True)])


@dataclass(eq=False)
class StarShape(Shape):
    cx: float = 50.0
    cy: float = 50.0
    outer: float = 50.0
    inner: float = 22.0
    points_count: int = 5
    rotation: float = 0.0

    kind = "star"
    label = "Star"

    def points(self) -> list[tuple[float, float]]:
        n = max(2, int(self.points_count))
        a0 = math.radians(self.rotation) - math.pi / 2
        pts = []
        for i in range(n * 2):
            r = self.outer if i % 2 == 0 else self.inner
            a = a0 + math.pi * i / n
            pts.append((self.cx + r * math.cos(a), self.cy + r * math.sin(a)))
        return pts

    def local_path(self) -> QPainterPath:
        return subpaths_to_qpath([path_from_points(self.points(), True)])


@dataclass(eq=False)
class LineShape(Shape):
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 100.0
    y2: float = 0.0

    kind = "line"
    label = "Line"

    def __post_init__(self) -> None:
        pass

    def local_path(self) -> QPainterPath:
        p = QPainterPath()
        p.moveTo(self.x1, self.y1)
        p.lineTo(self.x2, self.y2)
        return p


@dataclass(eq=False)
class TextShape(Shape):
    x: float = 0.0
    y: float = 0.0  # baseline
    text: str = "Text"
    font_family: str = "Sans Serif"
    font_size: float = 48.0
    bold: bool = False
    italic: bool = False
    letter_spacing: float = 0.0
    line_height: float = 1.2

    kind = "text"
    label = "Text"

    def qfont(self) -> QFont:
        f = QFont(self.font_family)
        f.setPixelSize(max(1, int(round(self.font_size))))
        f.setBold(self.bold)
        f.setItalic(self.italic)
        if self.letter_spacing:
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, self.letter_spacing)
        return f

    def local_path(self) -> QPainterPath:
        p = QPainterPath()
        font = self.qfont()
        for i, line in enumerate(self.text.split("\n")):
            p.addText(QPointF(self.x, self.y + i * self.font_size * self.line_height), font, line)
        return p


@dataclass(eq=False)
class GroupShape(Shape):
    children: list[Shape] = field(default_factory=list)

    kind = "group"
    label = "Group"

    def local_path(self) -> QPainterPath:
        p = QPainterPath()
        for c in self.children:
            if c.visible:
                p.addPath(c.path())
        return p

    def iter_descendants(self) -> Iterable[Shape]:
        for c in self.children:
            yield c
            if isinstance(c, GroupShape):
                yield from c.iter_descendants()

    def hit_test(self, x: float, y: float, tolerance: float = 3.0) -> bool:
        inv, ok = self.qtransform().inverted()
        p = inv.map(QPointF(x, y)) if ok else QPointF(x, y)
        return any(c.visible and c.hit_test(p.x(), p.y(), tolerance) for c in self.children)

    def to_path_shape(self) -> "PathShape":
        merged = PathShape(style=self.style.copy(), name=self.name or "Path")
        for c in self.children:
            if not c.visible:
                continue
            ps = c.to_path_shape()
            ps.apply_matrix(self.transform)
            ps.bake_transform()
            merged.subpaths.extend(ps.subpaths)
            merged.style = ps.style
        return merged

    def ungroup(self) -> list[Shape]:
        out = []
        for c in self.children:
            c = c.clone()
            c.apply_matrix(self.transform)
            out.append(c)
        return out


SHAPE_TYPES: dict[str, type[Shape]] = {
    cls.kind: cls
    for cls in (PathShape, RectShape, EllipseShape, PolygonShape, StarShape, LineShape, TextShape, GroupShape)
}


# ----------------------------------------------------------------------------
# Convenience operations
# ----------------------------------------------------------------------------
def translate_shape(shape: Shape, dx: float, dy: float) -> None:
    a, b, c, d, e, f = shape.transform
    shape.transform = (a, b, c, d, e + dx, f + dy)


def shapes_bounds(shapes: Iterable[Shape]) -> QRectF | None:
    rect: QRectF | None = None
    for s in shapes:
        r = s.bounds()
        rect = r if rect is None else rect.united(r)
    return rect


def iter_leaf_shapes(
    shapes: Iterable[Shape],
    parent_matrix: Matrix = IDENTITY,
    visible_only: bool = False,
) -> Iterable[tuple[Shape, Matrix]]:
    """Yield (leaf_shape, accumulated_parent_matrix) for all non-group shapes."""
    for s in shapes:
        if visible_only and not s.visible:
            continue
        if isinstance(s, GroupShape):
            yield from iter_leaf_shapes(s.children, then(s.transform, parent_matrix), visible_only=visible_only)
        else:
            yield s, parent_matrix


def flatten_to_paths(shapes: Iterable[Shape]) -> list[PathShape]:
    """Convert any shapes (including groups/text) into document-space PathShapes."""
    out = []
    for leaf, parent in iter_leaf_shapes(shapes, visible_only=True):
        ps = leaf.to_path_shape()
        if not is_identity(parent):
            ps.apply_matrix(parent)
            ps.bake_transform()
        out.append(ps)
    return out


# ----------------------------------------------------------------------------
# Serialization (native project format)
# ----------------------------------------------------------------------------
def _paint_to_obj(p: Paint) -> Any:
    if isinstance(p, Gradient):
        return {"gradient": {
            "kind": p.kind, "x1": p.x1, "y1": p.y1, "x2": p.x2, "y2": p.y2, "r": p.r,
            "stops": [[s.offset, s.color, s.opacity] for s in p.stops],
        }}
    return p


def _paint_from_obj(o: Any) -> Paint:
    if isinstance(o, dict) and "gradient" in o:
        g = o["gradient"]
        if not isinstance(g, dict):
            return None
        raw_stops = g.get("stops") or []
        stops = [
            GradientStop(float(s[0]), str(s[1]), float(s[2]) if len(s) > 2 else 1.0)
            for s in raw_stops
            if isinstance(s, (list, tuple)) and len(s) >= 2
        ]
        if not stops:
            stops = [GradientStop(0.0, "#FFFFFF"), GradientStop(1.0, "#000000")]
        return Gradient(
            kind=g.get("kind", "linear"), x1=float(g.get("x1", 0)), y1=float(g.get("y1", 0)),
            x2=float(g.get("x2", 1)), y2=float(g.get("y2", 0)), r=float(g.get("r", 0.5)),
            stops=stops,
        )
    return o


def style_to_dict(s: Style) -> dict:
    d = dict(s.__dict__)
    d["fill"] = _paint_to_obj(s.fill)
    d["stroke"] = _paint_to_obj(s.stroke)
    return d


_STYLE_FIELDS = {f.name for f in fields(Style)}


def style_from_dict(d: dict) -> Style:
    st = Style()
    if isinstance(d, dict):
        for k, v in d.items():
            if k in _STYLE_FIELDS:
                setattr(st, k, v)
        st.fill = _paint_from_obj(d.get("fill", st.fill))
        st.stroke = _paint_from_obj(d.get("stroke", st.stroke))
    return st


def shape_to_dict(shape: Shape) -> dict:
    d: dict[str, Any] = {"type": shape.kind}
    for k, v in shape.__dict__.items():
        if k.startswith("_"):
            continue
        if k == "style":
            d[k] = style_to_dict(v)
        elif k == "subpaths":
            d[k] = [{"closed": sp.closed, "nodes": [[n.x, n.y, n.in_x, n.in_y, n.out_x, n.out_y, n.kind] for n in sp.nodes]} for sp in v]
        elif k == "children":
            d[k] = [shape_to_dict(c) for c in v]
        elif k == "transform":
            d[k] = list(v)
        else:
            d[k] = copy.deepcopy(v)
    return d


def shape_from_dict(d: dict) -> Shape:
    cls = SHAPE_TYPES.get(d.get("type", "path"), PathShape)
    shape = cls()
    allowed = {f.name for f in fields(cls)}
    for k, v in d.items():
        if k == "type" or k not in allowed:
            continue
        if k == "style":
            shape.style = style_from_dict(v)
        elif k == "subpaths" and isinstance(v, list):
            shape.subpaths = [  # type: ignore[attr-defined]
                SubPath([Node(*n[:6], kind=n[6] if len(n) > 6 else "corner") for n in sp.get("nodes", [])], bool(sp.get("closed", False)))
                for sp in v
                if isinstance(sp, dict)
            ]
        elif k == "children" and isinstance(v, list):
            shape.children = [shape_from_dict(c) for c in v if isinstance(c, dict)]  # type: ignore[attr-defined]
        elif k == "transform":
            if isinstance(v, (list, tuple)) and len(v) == 6:
                shape.transform = tuple(float(x) for x in v)  # type: ignore[assignment]
        else:
            setattr(shape, k, v)
    return shape
