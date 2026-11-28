"""SVG 1.1 import and export for LaserCraft Studio 2.0.

Parses real SVG XML into editable :class:`VectorLayer` and :class:`Shape` trees
(preserving primitives, Bezier paths, groups, gradients, styles and transforms)
and exports clean, standards-compliant SVG (including a ``laser_friendly`` mode).
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from typing import Any
from xml.sax.saxutils import escape

from PyQt6.QtGui import QColor

from lasercraft.core.document import VectorLayer
from lasercraft.vector.model import (
    EPS,
    IDENTITY,
    EllipseShape,
    Gradient,
    GradientStop,
    GroupShape,
    LineShape,
    Matrix,
    Node,
    Paint,
    PathShape,
    PolygonShape,
    RectShape,
    Shape,
    StarShape,
    Style,
    SubPath,
    TextShape,
    is_identity,
    rotation,
    scaling,
    then,
    translation,
)

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"

# 96 DPI CSS pixel conversion factors
_UNIT_TO_PX: dict[str, float] = {
    "": 1.0,
    "px": 1.0,
    "in": 96.0,
    "cm": 96.0 / 2.54,
    "mm": 96.0 / 25.4,
    "pt": 96.0 / 72.0,
    "pc": 96.0 / 6.0,
}

_LEN_RE = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)\s*$")
_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_TRANSFORM_RE = re.compile(r"([a-zA-Z]+)\s*\(([^)]*)\)")
_URL_RE = re.compile(r"url\(\s*['\"]?#([^)'\"]+)['\"]?\s*\)")
_RGB_RE = re.compile(
    r"rgba?\(\s*([+-]?\d*\.?\d+%?)\s*[,\s]\s*([+-]?\d*\.?\d+%?)\s*[,\s]\s*([+-]?\d*\.?\d+%?)"
    r"(?:\s*[,/]\s*([+-]?\d*\.?\d+%?))?\s*\)"
)


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _esc_attr(val: Any) -> str:
    """Escape XML attribute value including single and double quotes."""
    return escape(str(val), {'"': "&quot;", "'": "&apos;"})


def _parse_first_length(val: str | None, default: float = 0.0, ref: float = 100.0) -> float:
    """Parse the first length token from a potentially whitespace/comma-separated list (e.g. ``<text x='40 55'>``)."""
    if not val:
        return default
    parts = val.replace(",", " ").split()
    return _parse_length(parts[0], default, ref) if parts else default


def _parse_length(val: str | None, default: float = 0.0, ref: float = 100.0) -> float:
    """Convert an SVG length string (with px, mm, cm, in, pt, pc, %) to 96-DPI px."""
    if not val:
        return default
    m = _LEN_RE.match(val.strip())
    if not m:
        return default
    num = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "%":
        return num * 0.01 * ref
    return num * _UNIT_TO_PX.get(unit, 1.0)


def _parse_float(val: str | None, default: float = 0.0) -> float:
    if val is None:
        return default
    s = val.strip()
    if not s:
        return default
    if s.endswith("%"):
        try:
            return float(s[:-1]) / 100.0
        except ValueError:
            return default
    try:
        return float(s)
    except ValueError:
        return _parse_length(s, default)


def _parse_color(val: str | None, defs: dict[str, Gradient] | None = None) -> tuple[Paint, float | None]:
    """Parse an SVG paint string into (Paint, optional_alpha_override)."""
    if val is None:
        return None, None
    s = val.strip()
    if not s or s.lower() in ("none", "transparent"):
        return None, None
    if s.lower() == "currentcolor":
        return "#000000", None

    # url(#gradId)
    m_url = _URL_RE.match(s)
    if m_url and defs is not None:
        gid = m_url.group(1)
        if gid in defs:
            g = defs[gid]
            return Gradient(
                kind=g.kind,
                stops=[GradientStop(st.offset, st.color, st.opacity) for st in g.stops],
                x1=g.x1,
                y1=g.y1,
                x2=g.x2,
                y2=g.y2,
                r=g.r,
            ), None
        return "#000000", None

    # rgb(...) / rgba(...)
    m_rgb = _RGB_RE.match(s.lower())
    if m_rgb:
        def _chan(tok: str) -> int:
            if tok.endswith("%"):
                return max(0, min(255, int(round(float(tok[:-1]) * 2.55))))
            return max(0, min(255, int(round(float(tok)))))

        r, g, b = _chan(m_rgb.group(1)), _chan(m_rgb.group(2)), _chan(m_rgb.group(3))
        alpha_ov: float | None = None
        if m_rgb.group(4) is not None:
            a_tok = m_rgb.group(4)
            alpha_ov = float(a_tok[:-1]) / 100.0 if a_tok.endswith("%") else float(a_tok)
            alpha_ov = max(0.0, min(1.0, alpha_ov))
        return f"#{r:02X}{g:02X}{b:02X}", alpha_ov

    # Hex #rgb / #rgba / #rrggbb / #rrggbbaa
    if s.startswith("#"):
        h = s[1:]
        if len(h) == 3:
            try:
                r, g, b = int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16)
                return f"#{r:02X}{g:02X}{b:02X}", None
            except ValueError:
                pass
        if len(h) == 4:
            try:
                r, g, b, a = int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16), int(h[3] * 2, 16)
                return f"#{r:02X}{g:02X}{b:02X}", a / 255.0
            except ValueError:
                pass
        if len(h) == 6:
            try:
                int(h, 16)
                return f"#{h.upper()}", None
            except ValueError:
                pass
        if len(h) == 8:
            try:
                int(h[:6], 16)
                a = int(h[6:8], 16) / 255.0
                return f"#{h[:6].upper()}", a
            except ValueError:
                pass

    # Named CSS colors via QColor
    qc = QColor(s)
    if qc.isValid():
        return f"#{qc.red():02X}{qc.green():02X}{qc.blue():02X}", None
    return "#000000", None


def _parse_transform(attr: str | None) -> Matrix:
    """Parse an SVG ``transform`` attribute into a :type:`Matrix`."""
    if not attr or not attr.strip():
        return IDENTITY
    mats: list[Matrix] = []
    for m in _TRANSFORM_RE.finditer(attr):
        fn = m.group(1).lower()
        nums = [float(x) for x in _NUM_RE.findall(m.group(2))]
        if fn == "matrix" and len(nums) >= 6:
            mats.append((nums[0], nums[1], nums[2], nums[3], nums[4], nums[5]))
        elif fn == "translate" and len(nums) >= 1:
            tx = nums[0]
            ty = nums[1] if len(nums) >= 2 else 0.0
            mats.append(translation(tx, ty))
        elif fn == "scale" and len(nums) >= 1:
            sx = nums[0]
            sy = nums[1] if len(nums) >= 2 else sx
            mats.append(scaling(sx, sy))
        elif fn == "rotate" and len(nums) >= 1:
            ang = nums[0]
            cx = nums[1] if len(nums) >= 3 else 0.0
            cy = nums[2] if len(nums) >= 3 else 0.0
            mats.append(rotation(ang, cx, cy))
        elif fn == "skewx" and len(nums) >= 1:
            t = math.tan(math.radians(nums[0]))
            mats.append((1.0, 0.0, t, 1.0, 0.0, 0.0))
        elif fn == "skewy" and len(nums) >= 1:
            t = math.tan(math.radians(nums[0]))
            mats.append((1.0, t, 0.0, 1.0, 0.0, 0.0))
    # SVG applies transforms right-to-left: T1 T2 => apply T2 first, then T1
    result = IDENTITY
    for mat in reversed(mats):
        result = then(result, mat)
    return result


# ----------------------------------------------------------------------------
# SVG elliptical arc -> cubic Beziers (W3C SVG 1.1 F.6.5 / F.6.6)
# ----------------------------------------------------------------------------
def _arc_to_cubics(
    x1: float,
    y1: float,
    rx: float,
    ry: float,
    phi_deg: float,
    large_arc: int,
    sweep: int,
    x2: float,
    y2: float,
) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
    """Convert an SVG elliptical arc into a list of cubic Bezier segments ``(c1, c2, end)``."""
    if abs(x1 - x2) < EPS and abs(y1 - y2) < EPS:
        return []
    rx, ry = abs(rx), abs(ry)
    if rx < EPS or ry < EPS:
        return [((x1, y1), (x2, y2), (x2, y2))]

    phi = math.radians(phi_deg % 360.0)
    cos_p, sin_p = math.cos(phi), math.sin(phi)

    # Step 1: transform midpoint to aligned coordinates
    dx2 = (x1 - x2) / 2.0
    dy2 = (y1 - y2) / 2.0
    x1p = cos_p * dx2 + sin_p * dy2
    y1p = -sin_p * dx2 + cos_p * dy2

    # Ensure radii are large enough
    rx2, ry2 = rx * rx, ry * ry
    x1p2, y1p2 = x1p * x1p, y1p * y1p
    lam = x1p2 / rx2 + y1p2 / ry2
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
        rx2, ry2 = rx * rx, ry * ry

    # Step 2: compute center (cxp, cyp)
    num = max(0.0, rx2 * ry2 - rx2 * y1p2 - ry2 * x1p2)
    den = rx2 * y1p2 + ry2 * x1p2
    coef = math.sqrt(num / den) if den > EPS else 0.0
    if bool(large_arc) == bool(sweep):
        coef = -coef
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)

    # Step 3: transform center back
    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2.0

    # Step 4: compute start angle theta1 and sweep dtheta
    def _vec_angle(ux: float, uy: float, vx: float, vy: float) -> float:
        dot = ux * vx + uy * vy
        mag = math.hypot(ux, uy) * math.hypot(vx, vy)
        if mag < EPS:
            return 0.0
        cos_a = max(-1.0, min(1.0, dot / mag))
        ang = math.acos(cos_a)
        if ux * vy - uy * vx < 0:
            ang = -ang
        return ang

    ux, uy = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx, vy = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    theta1 = _vec_angle(1.0, 0.0, ux, uy)
    dtheta = _vec_angle(ux, uy, vx, vy)
    if not sweep and dtheta > 0:
        dtheta -= 2.0 * math.pi
    elif sweep and dtheta < 0:
        dtheta += 2.0 * math.pi

    # Split into segments of at most pi/2
    n_segs = max(1, int(math.ceil(abs(dtheta) / (math.pi / 2.0))))
    delta = dtheta / n_segs
    alpha = (4.0 / 3.0) * math.tan(delta / 4.0)

    def _map_pt(px: float, py: float) -> tuple[float, float]:
        return (cx + cos_p * (rx * px) - sin_p * (ry * py), cy + sin_p * (rx * px) + cos_p * (ry * py))

    cubics: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]] = []
    t = theta1
    for i in range(n_segs):
        t2 = t + delta
        ct1, st1 = math.cos(t), math.sin(t)
        ct2, st2 = math.cos(t2), math.sin(t2)
        c1 = _map_pt(ct1 - alpha * st1, st1 + alpha * ct1)
        c2 = _map_pt(ct2 + alpha * st2, st2 - alpha * ct2)
        end = (x2, y2) if i == n_segs - 1 else _map_pt(ct2, st2)
        cubics.append((c1, c2, end))
        t = t2
    return cubics


# ----------------------------------------------------------------------------
# SVG path 'd' parser and serializer
# ----------------------------------------------------------------------------
class _PathScanner:
    """Scanner for SVG path ``d`` data supporting compact number & arc-flag syntax."""

    def __init__(self, d: str) -> None:
        self.d = d
        self.n = len(d)
        self.pos = 0

    def _skip_ws_comma(self) -> None:
        while self.pos < self.n and self.d[self.pos] in " \t\r\n,":
            self.pos += 1

    def peek_cmd(self) -> str | None:
        self._skip_ws_comma()
        if self.pos < self.n and self.d[self.pos].isalpha():
            return self.d[self.pos]
        return None

    def next_cmd(self) -> str | None:
        c = self.peek_cmd()
        if c is not None:
            self.pos += 1
        return c

    def has_number(self) -> bool:
        self._skip_ws_comma()
        if self.pos >= self.n:
            return False
        ch = self.d[self.pos]
        return ch.isdigit() or ch in "+-."

    def next_number(self) -> float:
        self._skip_ws_comma()
        m = _NUM_RE.match(self.d, self.pos)
        if not m:
            raise ValueError(f"Expected number at pos {self.pos} in path")
        self.pos = m.end()
        return float(m.group(0))

    def next_flag(self) -> int:
        self._skip_ws_comma()
        if self.pos < self.n and self.d[self.pos] in ("0", "1"):
            v = int(self.d[self.pos])
            self.pos += 1
            return v
        raise ValueError(f"Expected arc flag at pos {self.pos} in path")


def parse_svg_path_d(d: str) -> list[SubPath]:
    """Parse an SVG path ``d`` string into a list of editable :class:`SubPath` objects.

    Supports all SVG 1.1 path commands: ``M/m, L/l, H/h, V/v, C/c, S/s, Q/q, T/t, A/a, Z/z``.
    """
    if not d or not d.strip():
        return []

    scanner = _PathScanner(d)
    subpaths: list[SubPath] = []
    cur_sp: SubPath | None = None
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    last_cmd = ""
    last_c2: tuple[float, float] | None = None
    last_q: tuple[float, float] | None = None

    def _ensure_sp() -> SubPath:
        nonlocal cur_sp
        if cur_sp is None:
            cur_sp = SubPath([Node(cx, cy)])
            subpaths.append(cur_sp)
        return cur_sp

    def _add_cubic(c1x: float, c1y: float, c2x: float, c2y: float, ex: float, ey: float) -> None:
        nonlocal cx, cy
        sp = _ensure_sp()
        prev = sp.nodes[-1]
        prev.out_x, prev.out_y = c1x, c1y
        sp.nodes.append(Node(ex, ey, c2x, c2y))
        cx, cy = ex, ey

    def _add_line(ex: float, ey: float) -> None:
        nonlocal cx, cy
        sp = _ensure_sp()
        sp.nodes.append(Node(ex, ey))
        cx, cy = ex, ey

    cmd = ""
    try:
        while True:
            nxt = scanner.next_cmd()
            if nxt is not None:
                cmd = nxt
            elif not scanner.has_number():
                break
            else:
                # Implicit repeat command
                if cmd == "M":
                    cmd = "L"
                elif cmd == "m":
                    cmd = "l"
                elif not cmd or cmd in ("Z", "z"):
                    break

            if cmd in ("M", "m"):
                x = scanner.next_number()
                y = scanner.next_number()
                if cmd == "m":
                    x += cx
                    y += cy
                cx, cy = x, y
                sx, sy = x, y
                cur_sp = SubPath([Node(cx, cy)])
                subpaths.append(cur_sp)
                last_c2 = None
                last_q = None
                last_cmd = cmd
                # Subsequent coordinate pairs after M/m are implicit L/l
                while scanner.has_number():
                    lx = scanner.next_number()
                    ly = scanner.next_number()
                    if cmd == "m":
                        lx += cx
                        ly += cy
                    _add_line(lx, ly)
                    last_cmd = "l" if cmd == "m" else "L"

            elif cmd in ("L", "l"):
                while scanner.has_number():
                    x = scanner.next_number()
                    y = scanner.next_number()
                    if cmd == "l":
                        x += cx
                        y += cy
                    _add_line(x, y)
                last_c2 = None
                last_q = None
                last_cmd = cmd

            elif cmd in ("H", "h"):
                while scanner.has_number():
                    x = scanner.next_number()
                    if cmd == "h":
                        x += cx
                    _add_line(x, cy)
                last_c2 = None
                last_q = None
                last_cmd = cmd

            elif cmd in ("V", "v"):
                while scanner.has_number():
                    y = scanner.next_number()
                    if cmd == "v":
                        y += cy
                    _add_line(cx, y)
                last_c2 = None
                last_q = None
                last_cmd = cmd

            elif cmd in ("C", "c"):
                while scanner.has_number():
                    x1 = scanner.next_number()
                    y1 = scanner.next_number()
                    x2 = scanner.next_number()
                    y2 = scanner.next_number()
                    x = scanner.next_number()
                    y = scanner.next_number()
                    if cmd == "c":
                        x1 += cx
                        y1 += cy
                        x2 += cx
                        y2 += cy
                        x += cx
                        y += cy
                    _add_cubic(x1, y1, x2, y2, x, y)
                    last_c2 = (x2, y2)
                    last_q = None
                    last_cmd = cmd

            elif cmd in ("S", "s"):
                while scanner.has_number():
                    if last_cmd in ("C", "c", "S", "s") and last_c2 is not None:
                        x1 = 2.0 * cx - last_c2[0]
                        y1 = 2.0 * cy - last_c2[1]
                    else:
                        x1, y1 = cx, cy
                    x2 = scanner.next_number()
                    y2 = scanner.next_number()
                    x = scanner.next_number()
                    y = scanner.next_number()
                    if cmd == "s":
                        x2 += cx
                        y2 += cy
                        x += cx
                        y += cy
                    _add_cubic(x1, y1, x2, y2, x, y)
                    last_c2 = (x2, y2)
                    last_q = None
                    last_cmd = cmd

            elif cmd in ("Q", "q"):
                while scanner.has_number():
                    qx = scanner.next_number()
                    qy = scanner.next_number()
                    x = scanner.next_number()
                    y = scanner.next_number()
                    if cmd == "q":
                        qx += cx
                        qy += cy
                        x += cx
                        y += cy
                    # Elevate quadratic (P0, Q, P2) to cubic
                    c1x = cx + (2.0 / 3.0) * (qx - cx)
                    c1y = cy + (2.0 / 3.0) * (qy - cy)
                    c2x = x + (2.0 / 3.0) * (qx - x)
                    c2y = y + (2.0 / 3.0) * (qy - y)
                    _add_cubic(c1x, c1y, c2x, c2y, x, y)
                    last_q = (qx, qy)
                    last_c2 = None
                    last_cmd = cmd

            elif cmd in ("T", "t"):
                while scanner.has_number():
                    if last_cmd in ("Q", "q", "T", "t") and last_q is not None:
                        qx = 2.0 * cx - last_q[0]
                        qy = 2.0 * cy - last_q[1]
                    else:
                        qx, qy = cx, cy
                    x = scanner.next_number()
                    y = scanner.next_number()
                    if cmd == "t":
                        x += cx
                        y += cy
                    c1x = cx + (2.0 / 3.0) * (qx - cx)
                    c1y = cy + (2.0 / 3.0) * (qy - cy)
                    c2x = x + (2.0 / 3.0) * (qx - x)
                    c2y = y + (2.0 / 3.0) * (qy - y)
                    _add_cubic(c1x, c1y, c2x, c2y, x, y)
                    last_q = (qx, qy)
                    last_c2 = None
                    last_cmd = cmd

            elif cmd in ("A", "a"):
                while scanner.has_number():
                    rx = scanner.next_number()
                    ry = scanner.next_number()
                    rot = scanner.next_number()
                    large_arc = scanner.next_flag()
                    sweep = scanner.next_flag()
                    x = scanner.next_number()
                    y = scanner.next_number()
                    if cmd == "a":
                        x += cx
                        y += cy
                    for c1, c2, end in _arc_to_cubics(cx, cy, rx, ry, rot, large_arc, sweep, x, y):
                        _add_cubic(c1[0], c1[1], c2[0], c2[1], end[0], end[1])
                    last_c2 = None
                    last_q = None
                    last_cmd = cmd

            elif cmd in ("Z", "z"):
                if cur_sp is not None and cur_sp.nodes:
                    # Merge closing duplicate node into first node if coincident
                    if len(cur_sp.nodes) > 1:
                        first, last = cur_sp.nodes[0], cur_sp.nodes[-1]
                        if abs(first.x - last.x) <= 1e-4 and abs(first.y - last.y) <= 1e-4:
                            if last.has_in:
                                first.in_x = last.in_x - last.x + first.x
                                first.in_y = last.in_y - last.y + first.y
                            cur_sp.nodes.pop()
                    cur_sp.closed = True
                cx, cy = sx, sy
                cur_sp = None
                last_c2 = None
                last_q = None
                last_cmd = cmd
            else:
                break
    except ValueError:
        pass

    return [sp for sp in subpaths if sp.nodes]


def _fmt(v: float, precision: int = 2) -> str:
    if abs(v) < 10 ** (-(precision + 1)):
        v = 0.0
    s = f"{v:.{precision}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s if s != "-0" else "0"


def subpaths_to_svg_d(subpaths: list[SubPath], precision: int = 2) -> str:
    """Serialize a list of :class:`SubPath` objects to an SVG path ``d`` string."""
    parts: list[str] = []
    for sp in subpaths:
        if not sp.nodes:
            continue
        first = sp.nodes[0]
        parts.append(f"M{_fmt(first.x, precision)} {_fmt(first.y, precision)}")
        for a, b in sp.segments():
            if a.has_out or b.has_in:
                parts.append(
                    f"C{_fmt(a.out_x, precision)} {_fmt(a.out_y, precision)} "
                    f"{_fmt(b.in_x, precision)} {_fmt(b.in_y, precision)} "
                    f"{_fmt(b.x, precision)} {_fmt(b.y, precision)}"
                )
            else:
                parts.append(f"L{_fmt(b.x, precision)} {_fmt(b.y, precision)}")
        if sp.closed:
            parts.append("Z")
    return " ".join(parts)


# ----------------------------------------------------------------------------
# Style & gradient parsing
# ----------------------------------------------------------------------------
def _parse_inline_style(style_str: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if not style_str:
        return out
    for item in style_str.split(";"):
        if ":" in item:
            k, v = item.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


_STYLE_KEYS = {
    "fill",
    "stroke",
    "stroke-width",
    "opacity",
    "fill-opacity",
    "stroke-opacity",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-miterlimit",
    "stroke-dasharray",
    "fill-rule",
    "font-family",
    "font-size",
    "font-weight",
    "font-style",
    "display",
    "visibility",
}


def _merge_style_props(elem: ET.Element, inherited: dict[str, str]) -> dict[str, str]:
    """Merge inherited SVG presentation attributes with element attributes and inline style."""
    # Note: opacity is non-inherited in SVG (applied per-group); we keep inherited style attrs
    props = {k: v for k, v in inherited.items() if k not in ("opacity", "display")}
    for k, v in elem.attrib.items():
        lk = _strip_ns(k).lower()
        if lk in _STYLE_KEYS:
            props[lk] = v.strip()
    inline = _parse_inline_style(elem.attrib.get("style"))
    for k, v in inline.items():
        if k in _STYLE_KEYS:
            props[k] = v
    return props


def _build_style(props: dict[str, str], defs: dict[str, Gradient]) -> Style:
    st = Style()
    # SVG default fill is black if unspecified
    fill_raw = props.get("fill", "#000000")
    fill_paint, fill_a = _parse_color(fill_raw, defs)
    st.fill = fill_paint

    stroke_raw = props.get("stroke")
    if stroke_raw is not None:
        stroke_paint, stroke_a = _parse_color(stroke_raw, defs)
        st.stroke = stroke_paint
    else:
        st.stroke = None
        stroke_a = None

    if "stroke-width" in props:
        st.stroke_width = max(0.0, _parse_length(props["stroke-width"], 1.0))
    if "opacity" in props:
        st.opacity = max(0.0, min(1.0, _parse_float(props["opacity"], 1.0)))
    if "fill-opacity" in props:
        st.fill_opacity = max(0.0, min(1.0, _parse_float(props["fill-opacity"], 1.0)))
    if fill_a is not None:
        st.fill_opacity *= fill_a
    if "stroke-opacity" in props:
        st.stroke_opacity = max(0.0, min(1.0, _parse_float(props["stroke-opacity"], 1.0)))
    if stroke_a is not None:
        st.stroke_opacity *= stroke_a

    lc = props.get("stroke-linecap", "").lower()
    if lc in ("butt", "round", "square"):
        st.line_cap = lc
    lj = props.get("stroke-linejoin", "").lower()
    if lj in ("miter", "round", "bevel"):
        st.line_join = lj
    if "stroke-miterlimit" in props:
        st.miter_limit = max(1.0, _parse_float(props["stroke-miterlimit"], 4.0))
    fr = props.get("fill-rule", "").lower()
    if fr in ("nonzero", "evenodd"):
        st.fill_rule = fr

    dash_raw = props.get("stroke-dasharray", "").strip().lower()
    if dash_raw and dash_raw != "none":
        vals = [float(x) for x in _NUM_RE.findall(dash_raw)]
        if vals and any(v > 0 for v in vals):
            st.dash = vals

    return st


def _parse_defs(root: ET.Element) -> dict[str, Gradient]:
    """Collect all ``<linearGradient>`` and ``<radialGradient>`` definitions."""
    raw_elems: dict[str, ET.Element] = {}
    for elem in root.iter():
        tag = _strip_ns(elem.tag)
        if tag in ("linearGradient", "radialGradient"):
            gid = elem.attrib.get("id")
            if gid:
                raw_elems[gid] = elem

    grads: dict[str, Gradient] = {}

    def _resolve(gid: str, seen: set[str]) -> Gradient | None:
        if gid in grads:
            return grads[gid]
        if gid in seen or gid not in raw_elems:
            return None
        seen.add(gid)
        el = raw_elems[gid]
        tag = _strip_ns(el.tag)

        # Follow href / xlink:href inheritance
        href = el.attrib.get("href") or el.attrib.get(f"{{{XLINK_NS}}}href")
        base: Gradient | None = None
        if href and href.startswith("#"):
            base = _resolve(href[1:], seen)

        stops: list[GradientStop] = []
        for child in el:
            if _strip_ns(child.tag) == "stop":
                c_props = _merge_style_props(child, {})
                # Also check stop-color / stop-opacity in inline style & attrib
                inline = _parse_inline_style(child.attrib.get("style"))
                sc = inline.get("stop-color", child.attrib.get("stop-color", "#000000"))
                so_str = inline.get("stop-opacity", child.attrib.get("stop-opacity", "1"))
                color, alpha_ov = _parse_color(sc)
                color_hex = color if isinstance(color, str) else "#000000"
                so = max(0.0, min(1.0, _parse_float(so_str, 1.0)))
                if alpha_ov is not None:
                    so *= alpha_ov
                off = max(0.0, min(1.0, _parse_float(child.attrib.get("offset", "0"), 0.0)))
                stops.append(GradientStop(offset=off, color=color_hex, opacity=so))
        if not stops and base is not None:
            stops = [GradientStop(s.offset, s.color, s.opacity) for s in base.stops]
        if not stops:
            stops = [GradientStop(0.0, "#FFFFFF"), GradientStop(1.0, "#000000")]

        if tag == "radialGradient":
            g = Gradient(
                kind="radial",
                stops=stops,
                x1=_parse_float(el.attrib.get("cx"), base.x1 if base else 0.5),
                y1=_parse_float(el.attrib.get("cy"), base.y1 if base else 0.5),
                r=_parse_float(el.attrib.get("r"), base.r if base else 0.5),
            )
        else:
            g = Gradient(
                kind="linear",
                stops=stops,
                x1=_parse_float(el.attrib.get("x1"), base.x1 if base else 0.0),
                y1=_parse_float(el.attrib.get("y1"), base.y1 if base else 0.0),
                x2=_parse_float(el.attrib.get("x2"), base.x2 if base else 1.0),
                y2=_parse_float(el.attrib.get("y2"), base.y2 if base else 0.0),
            )
        grads[gid] = g
        return g

    for gid in list(raw_elems):
        _resolve(gid, set())
    return grads


# ----------------------------------------------------------------------------
# Element -> Shape conversion
# ----------------------------------------------------------------------------
def _elem_name(elem: ET.Element, fallback: str = "") -> str:
    return (
        elem.attrib.get(f"{{{INKSCAPE_NS}}}label")
        or elem.attrib.get("data-name")
        or elem.attrib.get("id")
        or fallback
    )


def _is_visible(props: dict[str, str]) -> bool:
    if props.get("display", "").lower() == "none":
        return False
    if props.get("visibility", "").lower() in ("hidden", "collapse"):
        return False
    return True


def _extract_text(elem: ET.Element) -> str:
    parts: list[str] = []
    if elem.text:
        parts.append(elem.text)
    for child in elem:
        ctag = _strip_ns(child.tag)
        if ctag == "tspan":
            sub = _extract_text(child)
            if sub:
                if parts and ("dy" in child.attrib or "y" in child.attrib):
                    parts.append("\n")
                parts.append(sub)
        if child.tail:
            parts.append(child.tail)
    return "".join(parts).strip()


def _parse_points_attr(pts_str: str) -> list[tuple[float, float]]:
    nums = [float(x) for x in _NUM_RE.findall(pts_str or "")]
    return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]


def _parse_element(
    elem: ET.Element,
    inherited_props: dict[str, str],
    defs: dict[str, Gradient],
) -> Shape | None:
    tag = _strip_ns(elem.tag)
    if tag in ("defs", "metadata", "title", "desc", "style", "clipPath", "mask", "filter", "script"):
        return None

    props = _merge_style_props(elem, inherited_props)
    vis = _is_visible(props)
    mat = _parse_transform(elem.attrib.get("transform"))
    name = _elem_name(elem)

    if tag == "g":
        children: list[Shape] = []
        for child in elem:
            sh = _parse_element(child, props, defs)
            if sh is not None:
                children.append(sh)
        if not children:
            return None
        grp_style = Style(fill=None, stroke=None, opacity=max(0.0, min(1.0, _parse_float(props.get("opacity"), 1.0))))
        return GroupShape(
            style=grp_style,
            transform=mat,
            name=name or "Group",
            visible=vis,
            children=children,
        )

    style = _build_style(props, defs)

    if tag == "path":
        d = elem.attrib.get("d", "")
        sps = parse_svg_path_d(d)
        if not sps:
            return None
        return PathShape(style=style, transform=mat, name=name or "Path", visible=vis, subpaths=sps)

    if tag == "rect":
        x = _parse_length(elem.attrib.get("x"), 0.0)
        y = _parse_length(elem.attrib.get("y"), 0.0)
        w = _parse_length(elem.attrib.get("width"), 0.0)
        h = _parse_length(elem.attrib.get("height"), 0.0)
        rx = _parse_length(elem.attrib.get("rx"), 0.0)
        ry = _parse_length(elem.attrib.get("ry"), 0.0)
        if w <= 0 or h <= 0:
            return None
        return RectShape(
            style=style, transform=mat, name=name or "Rectangle", visible=vis, x=x, y=y, w=w, h=h, rx=rx, ry=ry
        )

    if tag == "circle":
        cx = _parse_length(elem.attrib.get("cx"), 0.0)
        cy = _parse_length(elem.attrib.get("cy"), 0.0)
        r = _parse_length(elem.attrib.get("r"), 0.0)
        if r <= 0:
            return None
        return EllipseShape(style=style, transform=mat, name=name or "Circle", visible=vis, cx=cx, cy=cy, rx=r, ry=r)

    if tag == "ellipse":
        cx = _parse_length(elem.attrib.get("cx"), 0.0)
        cy = _parse_length(elem.attrib.get("cy"), 0.0)
        rx = _parse_length(elem.attrib.get("rx"), 0.0)
        ry = _parse_length(elem.attrib.get("ry"), 0.0)
        if rx <= 0 or ry <= 0:
            return None
        return EllipseShape(
            style=style, transform=mat, name=name or "Ellipse", visible=vis, cx=cx, cy=cy, rx=rx, ry=ry
        )

    if tag == "line":
        x1 = _parse_length(elem.attrib.get("x1"), 0.0)
        y1 = _parse_length(elem.attrib.get("y1"), 0.0)
        x2 = _parse_length(elem.attrib.get("x2"), 0.0)
        y2 = _parse_length(elem.attrib.get("y2"), 0.0)
        if "fill" not in props:
            style.fill = None
        if "stroke" not in props:
            style.stroke = "#000000"
        return LineShape(
            style=style, transform=mat, name=name or "Line", visible=vis, x1=x1, y1=y1, x2=x2, y2=y2
        )

    if tag in ("polyline", "polygon"):
        pts = _parse_points_attr(elem.attrib.get("points", ""))
        if len(pts) < 2:
            return None
        sp = SubPath([Node(x, y) for x, y in pts], closed=(tag == "polygon"))
        if tag == "polyline" and "fill" not in props:
            style.fill = None
        return PathShape(
            style=style, transform=mat, name=name or tag.capitalize(), visible=vis, subpaths=[sp]
        )

    if tag == "text":
        txt = _extract_text(elem)
        if not txt:
            return None
        x = _parse_first_length(elem.attrib.get("x"), 0.0)
        y = _parse_first_length(elem.attrib.get("y"), 0.0)
        family = props.get("font-family", "Sans Serif").split(",")[0].strip().strip("'\"") or "Sans Serif"
        fsize = max(1.0, _parse_length(props.get("font-size"), 16.0))
        fw = props.get("font-weight", "").lower()
        bold = fw in ("bold", "bolder") or (fw.isdigit() and int(fw) >= 600)
        italic = props.get("font-style", "").lower() in ("italic", "oblique")
        return TextShape(
            style=style,
            transform=mat,
            name=name or "Text",
            visible=vis,
            x=x,
            y=y,
            text=txt,
            font_family=family,
            font_size=fsize,
            bold=bold,
            italic=italic,
        )

    return None


def import_svg(path_or_str: str, is_file: bool = True) -> tuple[float, float, list[VectorLayer]]:
    """Parse an SVG file or XML string into ``(width, height, list[VectorLayer])``.

    Every SVG element is imported as an editable vector :class:`Shape` (not rasterized).
    Top-level ``<g>`` elements with ``id``, ``data-name``, or ``inkscape:label`` become
    separate :class:`VectorLayer` instances.
    """
    if is_file:
        with open(path_or_str, "r", encoding="utf-8", errors="replace") as fh:
            xml_text = fh.read()
    else:
        xml_text = path_or_str

    root = ET.fromstring(xml_text)

    # Parse viewBox and width/height
    vb_attr = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    vb: tuple[float, float, float, float] | None = None
    if vb_attr:
        nums = [float(x) for x in _NUM_RE.findall(vb_attr)]
        if len(nums) >= 4 and nums[2] > 0 and nums[3] > 0:
            vb = (nums[0], nums[1], nums[2], nums[3])

    w_attr = root.attrib.get("width")
    h_attr = root.attrib.get("height")
    w_parsed = _parse_length(w_attr, -1.0, ref=vb[2] if vb else 512.0) if w_attr else -1.0
    h_parsed = _parse_length(h_attr, -1.0, ref=vb[3] if vb else 512.0) if h_attr else -1.0
    if w_parsed > 0 and h_parsed > 0:
        width, height = w_parsed, h_parsed
    elif w_parsed > 0 and vb is not None:
        width = w_parsed
        height = w_parsed * (vb[3] / vb[2])
    elif h_parsed > 0 and vb is not None:
        height = h_parsed
        width = h_parsed * (vb[2] / vb[3])
    else:
        width = w_parsed if w_parsed > 0 else (vb[2] if vb else 512.0)
        height = h_parsed if h_parsed > 0 else (vb[3] if vb else 512.0)

    # Compute viewBox -> document pixel transform
    vb_matrix = IDENTITY
    if vb is not None:
        vx, vy, vw, vh = vb
        sx = width / vw
        sy = height / vh
        if abs(vx) > EPS or abs(vy) > EPS or abs(sx - 1.0) > EPS or abs(sy - 1.0) > EPS:
            vb_matrix = then(translation(-vx, -vy), scaling(sx, sy))

    defs = _parse_defs(root)
    root_props = _merge_style_props(root, {})

    layers: list[VectorLayer] = []
    loose_shapes: list[Shape] = []

    def _apply_vb(sh: Shape) -> Shape:
        if not is_identity(vb_matrix):
            sh.apply_matrix(vb_matrix)
        return sh

    def _flush_loose() -> None:
        nonlocal loose_shapes
        if loose_shapes:
            layers.append(VectorLayer(name="SVG Layer", shapes=loose_shapes))
            loose_shapes = []

    for child in root:
        tag = _strip_ns(child.tag)
        if tag in ("defs", "metadata", "title", "desc", "style", "clipPath", "mask", "filter", "script"):
            continue
        if tag == "g":
            label = (
                child.attrib.get(f"{{{INKSCAPE_NS}}}label")
                or child.attrib.get("data-name")
                or child.attrib.get("id")
            )
            g_props = _merge_style_props(child, root_props)
            g_mat = _parse_transform(child.attrib.get("transform"))
            g_vis = _is_visible(g_props)
            g_op = max(0.0, min(1.0, _parse_float(g_props.get("opacity"), 1.0)))

            if label:
                _flush_loose()
                layer_shapes: list[Shape] = []
                combined_parent = then(g_mat, vb_matrix)
                for sub in child:
                    sh = _parse_element(sub, g_props, defs)
                    if sh is not None:
                        if not is_identity(combined_parent):
                            sh.apply_matrix(combined_parent)
                        layer_shapes.append(sh)
                if layer_shapes:
                    layers.append(
                        VectorLayer(
                            name=label,
                            visible=g_vis,
                            opacity=g_op,
                            shapes=layer_shapes,
                        )
                    )
            else:
                sh = _parse_element(child, root_props, defs)
                if sh is not None:
                    loose_shapes.append(_apply_vb(sh))
        else:
            sh = _parse_element(child, root_props, defs)
            if sh is not None:
                loose_shapes.append(_apply_vb(sh))

    _flush_loose()

    if not layers:
        layers.append(VectorLayer(name="SVG Layer", shapes=[]))

    return float(width), float(height), layers


# ----------------------------------------------------------------------------
# SVG 1.1 export
# ----------------------------------------------------------------------------
def _matrix_to_svg(m: Matrix, precision: int = 4) -> str:
    if is_identity(m):
        return ""
    a, b, c, d, e, f = m
    if abs(a - 1.0) < EPS and abs(b) < EPS and abs(c) < EPS and abs(d - 1.0) < EPS:
        return f"translate({_fmt(e, precision)},{_fmt(f, precision)})"
    return (
        f"matrix({_fmt(a, precision)},{_fmt(b, precision)},{_fmt(c, precision)},"
        f"{_fmt(d, precision)},{_fmt(e, precision)},{_fmt(f, precision)})"
    )


class _SvgExporter:
    def __init__(self, precision: int = 2, laser_friendly: bool = False) -> None:
        self.precision = precision
        self.laser_friendly = laser_friendly
        self.defs: list[str] = []
        self._grad_counter = 0

    def _register_gradient(self, g: Gradient) -> str:
        self._grad_counter += 1
        gid = f"grad_{self._grad_counter}"
        p = self.precision
        stops_xml = "".join(
            f'<stop offset="{_fmt(s.offset * 100.0, p)}%" stop-color="{_esc_attr(s.color)}"'
            + (f' stop-opacity="{_fmt(s.opacity, 3)}"' if s.opacity < 1.0 - 1e-4 else "")
            + "/>"
            for s in g.stops
        )
        if g.kind == "radial":
            self.defs.append(
                f'<radialGradient id="{gid}" cx="{_fmt(g.x1, p)}" cy="{_fmt(g.y1, p)}" r="{_fmt(g.r, p)}">'
                f"{stops_xml}</radialGradient>"
            )
        else:
            self.defs.append(
                f'<linearGradient id="{gid}" x1="{_fmt(g.x1, p)}" y1="{_fmt(g.y1, p)}" '
                f'x2="{_fmt(g.x2, p)}" y2="{_fmt(g.y2, p)}">{stops_xml}</linearGradient>'
            )
        return f"url(#{gid})"

    def _paint_attr(self, paint: Paint) -> str:
        if paint is None:
            return "none"
        if isinstance(paint, Gradient):
            if self.laser_friendly:
                return paint.stops[0].color if paint.stops else "#000000"
            return self._register_gradient(paint)
        return str(paint)

    def _style_attrs(self, st: Style) -> list[str]:
        p = self.precision
        attrs = [f'fill="{_esc_attr(self._paint_attr(st.fill))}"']
        if st.fill is not None and st.fill_rule == "evenodd":
            attrs.append('fill-rule="evenodd"')
        if st.fill is not None and st.fill_opacity < 1.0 - 1e-4 and not self.laser_friendly:
            attrs.append(f'fill-opacity="{_fmt(st.fill_opacity, 3)}"')
        if st.stroke is not None and st.stroke_width > 0:
            attrs.append(f'stroke="{_esc_attr(self._paint_attr(st.stroke))}"')
            attrs.append(f'stroke-width="{_fmt(st.stroke_width, p)}"')
            if st.stroke_opacity < 1.0 - 1e-4 and not self.laser_friendly:
                attrs.append(f'stroke-opacity="{_fmt(st.stroke_opacity, 3)}"')
            if not self.laser_friendly:
                if st.line_cap != "butt":
                    attrs.append(f'stroke-linecap="{_esc_attr(st.line_cap)}"')
                if st.line_join != "miter":
                    attrs.append(f'stroke-linejoin="{_esc_attr(st.line_join)}"')
            if st.dash:
                attrs.append(f'stroke-dasharray="{",".join(_fmt(d, p) for d in st.dash)}"')
        else:
            attrs.append('stroke="none"')
        if st.opacity < 1.0 - 1e-4 and not self.laser_friendly:
            attrs.append(f'opacity="{_fmt(st.opacity, 3)}"')
        return attrs

    def shape_to_xml(self, shape: Shape, indent: str = "    ") -> str:
        if not shape.visible:
            return ""
        p = self.precision

        if self.laser_friendly:
            if isinstance(shape, GroupShape):
                lines: list[str] = []
                for c in shape.ungroup():
                    xml = self.shape_to_xml(c, indent)
                    if xml:
                        lines.append(xml)
                return "\n".join(lines)
            ps = shape.to_path_shape()
            d = subpaths_to_svg_d(ps.subpaths, p)
            if not d:
                return ""
            attrs = [f'd="{d}"'] + self._style_attrs(ps.style)
            return f"{indent}<path {' '.join(attrs)}/>"

        common: list[str] = []
        if shape.name:
            common.append(f'data-name="{_esc_attr(shape.name)}"')
        tf = _matrix_to_svg(shape.transform, max(4, p))
        if tf:
            common.append(f'transform="{tf}"')

        if isinstance(shape, GroupShape):
            g_attrs = list(common)
            if shape.style.opacity < 1.0 - 1e-4:
                g_attrs.append(f'opacity="{_fmt(shape.style.opacity, 3)}"')
            inner = [self.shape_to_xml(c, indent + "  ") for c in shape.children]
            inner = [x for x in inner if x]
            attr_str = (" " + " ".join(g_attrs)) if g_attrs else ""
            if not inner:
                return f"{indent}<g{attr_str}/>"
            return f"{indent}<g{attr_str}>\n" + "\n".join(inner) + f"\n{indent}</g>"

        s_attrs = self._style_attrs(shape.style)

        if isinstance(shape, RectShape):
            rx_x = shape.x + shape.w if shape.w < 0 else shape.x
            rx_y = shape.y + shape.h if shape.h < 0 else shape.y
            rw = abs(shape.w)
            rh = abs(shape.h)
            attrs = [
                f'x="{_fmt(rx_x, p)}"',
                f'y="{_fmt(rx_y, p)}"',
                f'width="{_fmt(rw, p)}"',
                f'height="{_fmt(rh, p)}"',
            ]
            if shape.rx > 0:
                attrs.append(f'rx="{_fmt(shape.rx, p)}"')
            if shape.ry > 0:
                attrs.append(f'ry="{_fmt(shape.ry, p)}"')
            return f"{indent}<rect {' '.join(attrs + s_attrs + common)}/>"

        if isinstance(shape, EllipseShape):
            attrs = [
                f'cx="{_fmt(shape.cx, p)}"',
                f'cy="{_fmt(shape.cy, p)}"',
                f'rx="{_fmt(abs(shape.rx), p)}"',
                f'ry="{_fmt(abs(shape.ry), p)}"',
            ]
            return f"{indent}<ellipse {' '.join(attrs + s_attrs + common)}/>"

        if isinstance(shape, LineShape):
            attrs = [
                f'x1="{_fmt(shape.x1, p)}"',
                f'y1="{_fmt(shape.y1, p)}"',
                f'x2="{_fmt(shape.x2, p)}"',
                f'y2="{_fmt(shape.y2, p)}"',
            ]
            return f"{indent}<line {' '.join(attrs + s_attrs + common)}/>"

        if isinstance(shape, TextShape):
            attrs = [
                f'x="{_fmt(shape.x, p)}"',
                f'y="{_fmt(shape.y, p)}"',
                f'font-family="{_esc_attr(shape.font_family)}"',
                f'font-size="{_fmt(shape.font_size, p)}"',
            ]
            if shape.bold:
                attrs.append('font-weight="bold"')
            if shape.italic:
                attrs.append('font-style="italic"')
            lines_txt = shape.text.split("\n")
            if len(lines_txt) == 1:
                return f"{indent}<text {' '.join(attrs + s_attrs + common)}>{escape(lines_txt[0])}</text>"
            tspans = "".join(
                f'<tspan x="{_fmt(shape.x, p)}" dy="{_fmt(0.0 if i == 0 else shape.font_size * shape.line_height, p)}">'
                f"{escape(ln)}</tspan>"
                for i, ln in enumerate(lines_txt)
            )
            return f"{indent}<text {' '.join(attrs + s_attrs + common)}>{tspans}</text>"

        if isinstance(shape, (PolygonShape, StarShape)):
            pts = " ".join(f"{_fmt(x, p)},{_fmt(y, p)}" for x, y in shape.points())
            attrs = [f'points="{pts}"'] + s_attrs + common
            return f"{indent}<polygon {' '.join(attrs)}/>"

        if isinstance(shape, PathShape):
            d = subpaths_to_svg_d(shape.subpaths, p)
            if not d:
                return ""
            attrs = [f'd="{d}"'] + s_attrs + common
            return f"{indent}<path {' '.join(attrs)}/>"

        # Fallback: convert any other shape to path
        ps = shape.to_path_shape()
        d = subpaths_to_svg_d(ps.subpaths, p)
        if not d:
            return ""
        attrs = [f'd="{d}"'] + s_attrs + common
        return f"{indent}<path {' '.join(attrs)}/>"


def export_svg(
    width: float,
    height: float,
    layers: list[VectorLayer],
    laser_friendly: bool = False,
    precision: int = 2,
    dpi: float = 96.0,
) -> str:
    """Export ``layers`` to a clean, valid SVG 1.1 string.

    When ``laser_friendly=True``, shapes and text are converted to clean ``<path>``
    elements with baked transforms and explicit ``mm`` physical dimensions (at ``dpi``).
    """
    exp = _SvgExporter(precision=precision, laser_friendly=laser_friendly)
    body_lines: list[str] = []
    used_ids: set[str] = set()

    for idx, layer in enumerate(layers):
        if not layer.visible:
            continue
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", layer.name or f"layer_{idx + 1}")
        if not safe_id or not safe_id[0].isalpha():
            safe_id = f"layer_{safe_id}"
        base_id = safe_id
        suffix = 2
        while safe_id in used_ids:
            safe_id = f"{base_id}_{suffix}"
            suffix += 1
        used_ids.add(safe_id)
        g_attrs = [f'id="{_esc_attr(safe_id)}"', f'data-name="{_esc_attr(layer.name)}"']
        if layer.opacity < 1.0 - 1e-4 and not laser_friendly:
            g_attrs.append(f'opacity="{_fmt(layer.opacity, 3)}"')
        shape_lines = [exp.shape_to_xml(sh, "    ") for sh in layer.shapes]
        shape_lines = [x for x in shape_lines if x]
        body_lines.append(f'  <g {" ".join(g_attrs)}>')
        body_lines.extend(shape_lines)
        body_lines.append("  </g>")

    if laser_friendly:
        eff_dpi = max(1.0, float(dpi))
        w_mm = width * 25.4 / eff_dpi
        h_mm = height * 25.4 / eff_dpi
        w_str = f"{_fmt(w_mm, 3)}mm"
        h_str = f"{_fmt(h_mm, 3)}mm"
    else:
        w_str = f"{_fmt(width, precision)}px"
        h_str = f"{_fmt(height, precision)}px"

    vb_str = f"0 0 {_fmt(width, precision)} {_fmt(height, precision)}"
    header = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="{SVG_NS}" version="1.1" width="{w_str}" height="{h_str}" viewBox="{vb_str}">'
    )
    parts = [header]
    if exp.defs:
        parts.append("  <defs>")
        for d_line in exp.defs:
            parts.append(f"    {d_line}")
        parts.append("  </defs>")
    parts.extend(body_lines)
    parts.append("</svg>\n")
    return "\n".join(parts)


def svg_stats(svg_str: str) -> dict[str, int]:
    """Compute basic statistics (``paths``, ``nodes``, ``groups``, ``bytes``) for an SVG string."""
    raw_bytes = len(svg_str.encode("utf-8"))
    paths = 0
    nodes = 0
    groups = 0
    try:
        root = ET.fromstring(svg_str)
        for el in root.iter():
            tag = _strip_ns(el.tag)
            if tag == "g":
                groups += 1
            elif tag == "path":
                paths += 1
                sps = parse_svg_path_d(el.attrib.get("d", ""))
                nodes += sum(len(sp.nodes) for sp in sps)
            elif tag in ("rect", "circle", "ellipse"):
                paths += 1
                nodes += 4
            elif tag == "line":
                paths += 1
                nodes += 2
            elif tag in ("polyline", "polygon"):
                paths += 1
                nodes += len(_parse_points_attr(el.attrib.get("points", "")))
    except ET.ParseError:
        pass
    return {"paths": paths, "nodes": nodes, "groups": groups, "bytes": raw_bytes}
