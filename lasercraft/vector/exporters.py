"""Pure-Python & Qt vector format exporters/importers: Vector PDF, DXF (R12/R2000), and EPS."""

from __future__ import annotations

import math
import os
import tempfile
from typing import Iterable

import numpy as np
from PyQt6.QtCore import QMarginsF, QPointF, QRectF, QSizeF
from PyQt6.QtGui import QColor, QPageLayout, QPageSize, QPainter, QPainterPath, QPdfWriter

from lasercraft.core.document import VectorLayer
from lasercraft.core.render import paint_document, qimage_from_rgba
from lasercraft.vector.model import (
    EllipseShape,
    GroupShape,
    LineShape,
    Node,
    PathShape,
    Style,
    SubPath,
    TextShape,
)
from lasercraft.vector.render import paint_shapes


# ----------------------------------------------------------------------------
# 1. True Vector-Preserving PDF Export (via Qt QPdfWriter)
# ----------------------------------------------------------------------------
def export_vector_pdf(
    output_path: str,
    width_px: float,
    height_px: float,
    vector_layers: list[VectorLayer],
    *,
    dpi: float = 96.0,
    background_rgba: np.ndarray | None = None,
    bg_color: tuple[int, int, int] = (255, 255, 255),
    include_raster: bool = True,
) -> dict[str, int | str]:
    """Write a true vector-preserving PDF document using Qt's native QPdfWriter."""
    w_px = max(1.0, float(width_px))
    h_px = max(1.0, float(height_px))
    dpi_val = max(36.0, float(dpi))
    w_mm = (w_px / dpi_val) * 25.4
    h_mm = (h_px / dpi_val) * 25.4

    parent = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".lc_pdf_", suffix=".pdf", dir=parent)
    os.close(fd)
    try:
        writer = QPdfWriter(tmp)
        writer.setResolution(int(round(dpi_val)))
        page_sz = QPageSize(QSizeF(w_mm, h_mm), QPageSize.Unit.Millimeter, "Custom")
        layout = QPageLayout(page_sz, QPageLayout.Orientation.Portrait, QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
        writer.setPageLayout(layout)
        writer.setTitle(os.path.splitext(os.path.basename(output_path))[0])
        writer.setCreator("LaserCraft Studio")

        painter = QPainter(writer)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Map document pixels -> PDF device pixels cleanly
        dev_w = max(1.0, float(writer.width()))
        dev_h = max(1.0, float(writer.height()))
        painter.scale(dev_w / w_px, dev_h / h_px)

        painter.fillRect(QRectF(0, 0, w_px, h_px), QColor(*bg_color))
        if include_raster and background_rgba is not None and background_rgba.size > 0:
            qimg = qimage_from_rgba(background_rgba, premultiplied=True)
            painter.drawImage(QRectF(0, 0, w_px, h_px), qimg)

        for vl in vector_layers:
            if vl.visible:
                paint_shapes(painter, vl.shapes, opacity=vl.opacity)

        painter.end()
        os.replace(tmp, output_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return {
        "path": output_path,
        "format": "PDF",
        "width": int(round(w_px)),
        "height": int(round(h_px)),
        "bytes": os.path.getsize(output_path),
    }


# ----------------------------------------------------------------------------
# 2. Pure-Python AutoCAD ASCII DXF (R12 compatible for LightBurn / CAD / Laser)
# ----------------------------------------------------------------------------
def _aci_from_hex(hex_color: str | None) -> int:
    """Map hex stroke color to standard AutoCAD Color Index (ACI)."""
    if not hex_color:
        return 7  # white/black default
    c = QColor(hex_color)
    r, g, b = c.red(), c.green(), c.blue()
    if r > 180 and g < 110 and b < 110:
        return 1  # Red (Cut)
    if r > 180 and g > 140 and b < 90:
        return 2  # Yellow/Amber (Engrave)
    if g > 160 and r < 110 and b < 110:
        return 3  # Green
    if b > 160 and g > 140 and r < 120:
        return 4  # Cyan (Score)
    if b > 170 and r < 110 and g < 110:
        return 5  # Blue
    if r > 140 and b > 140 and g < 120:
        return 6  # Magenta (Mark)
    return 7


def _sample_subpaths_mm(path: QPainterPath, height_px: float, px_to_mm: float) -> list[tuple[list[tuple[float, float]], bool]]:
    """Flatten a QPainterPath into clean mm polylines (with DXF Y-up coordinate flip)."""
    out: list[tuple[list[tuple[float, float]], bool]] = []
    for poly in path.toSubpathPolygons():
        if poly.count() < 2:
            continue
        pts = [(pt.x() * px_to_mm, (height_px - pt.y()) * px_to_mm) for pt in poly]
        closed = len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 0.05
        if closed:
            pts = pts[:-1]
        if len(pts) >= 2:
            out.append((pts, closed))
    return out


def export_dxf_string(
    width_px: float,
    height_px: float,
    layers: list[VectorLayer],
    *,
    dpi: float = 96.0,
) -> str:
    """Export ``VectorLayer``s to clean R12 ASCII DXF in millimeters."""
    px_to_mm = 25.4 / max(1.0, float(dpi))
    h_px = max(1.0, float(height_px))
    w_mm = max(1.0, float(width_px)) * px_to_mm
    h_mm = h_px * px_to_mm

    lines: list[str] = [
        "0", "SECTION",
        "2", "HEADER",
        "9", "$ACADVER", "1", "AC1009",
        "9", "$INSUNITS", "70", "4",  # millimeters
        "9", "$EXTMIN", "10", "0.0", "20", "0.0",
        "9", "$EXTMAX", "10", f"{w_mm:.4f}", "20", f"{h_mm:.4f}",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "ENTITIES",
    ]

    def _emit_shape(shape, layer_name: str) -> None:
        if not shape.visible:
            return
        if isinstance(shape, GroupShape):
            for c in shape.children:
                _emit_shape(c, layer_name)
            return
        aci = _aci_from_hex(shape.style.stroke or shape.style.fill)
        safe_lyr = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in layer_name)[:31] or "0"
        qpath = shape.path()
        for pts, closed in _sample_subpaths_mm(qpath, h_px, px_to_mm):
            if len(pts) == 2 and not closed:
                lines.extend([
                    "0", "LINE",
                    "8", safe_lyr,
                    "62", str(aci),
                    "10", f"{pts[0][0]:.4f}", "20", f"{pts[0][1]:.4f}",
                    "11", f"{pts[1][0]:.4f}", "21", f"{pts[1][1]:.4f}",
                ])
            else:
                lines.extend([
                    "0", "POLYLINE",
                    "8", safe_lyr,
                    "62", str(aci),
                    "66", "1",
                    "70", "1" if closed else "0",
                ])
                for x, y in pts:
                    lines.extend([
                        "0", "VERTEX",
                        "8", safe_lyr,
                        "10", f"{x:.4f}", "20", f"{y:.4f}",
                    ])
                lines.extend(["0", "SEQEND"])

    for vl in layers:
        if not vl.visible:
            continue
        for s in vl.shapes:
            _emit_shape(s, vl.name)

    lines.extend(["0", "ENDSEC", "0", "EOF", ""])
    return "\n".join(lines)


def export_dxf(
    output_path: str,
    width_px: float,
    height_px: float,
    layers: list[VectorLayer],
    *,
    dpi: float = 96.0,
) -> dict[str, int | str]:
    text = export_dxf_string(width_px, height_px, layers, dpi=dpi)
    parent = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".lc_dxf_", suffix=".dxf", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, output_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return {
        "path": output_path,
        "format": "DXF",
        "width": int(round(width_px)),
        "height": int(round(height_px)),
        "bytes": os.path.getsize(output_path),
    }


def _hex_from_aci(aci: int) -> str:
    return {
        1: "#ef4444",
        2: "#f59e0b",
        3: "#22c55e",
        4: "#38bdf8",
        5: "#3b82f6",
        6: "#a855f7",
        7: "#111827",
    }.get(aci, "#ef4444")


def import_dxf(path: str, *, dpi: float = 96.0) -> tuple[float, float, list[VectorLayer]]:
    """Parse an ASCII DXF file (LINE, CIRCLE, ARC, LWPOLYLINE, POLYLINE) into editable VectorLayers."""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        raw_lines = [ln.strip() for ln in f.readlines()]

    pairs: list[tuple[int, str]] = []
    i = 0
    while i + 1 < len(raw_lines):
        try:
            code = int(raw_lines[i])
        except ValueError:
            i += 1
            continue
        pairs.append((code, raw_lines[i + 1]))
        i += 2

    mm_to_px = max(1.0, float(dpi)) / 25.4
    in_entities = False
    raw_entities: list[tuple[str, str, int, list[tuple[float, float]], bool]] = []
    idx = 0
    n = len(pairs)

    while idx < n:
        code, val = pairs[idx]
        if code == 2 and val == "ENTITIES":
            in_entities = True
            idx += 1
            continue
        if in_entities and code == 0 and val == "ENDSEC":
            break
        if not in_entities:
            idx += 1
            continue

        if code == 0 and val in ("LINE", "CIRCLE", "ARC", "LWPOLYLINE", "POLYLINE"):
            etype = val
            lyr_name = "DXF"
            aci = 1
            data: dict[int, float] = {}
            xs: list[float] = []
            ys: list[float] = []
            flags = 0
            idx += 1
            if etype == "POLYLINE":
                while idx < n and not (pairs[idx][0] == 0 and pairs[idx][1] == "SEQEND"):
                    c, v = pairs[idx]
                    if c == 0 and v == "VERTEX":
                        vx = vy = 0.0
                        idx += 1
                        while idx < n and pairs[idx][0] != 0:
                            vc, vv = pairs[idx]
                            if vc == 10:
                                vx = float(vv)
                            elif vc == 20:
                                vy = float(vv)
                            idx += 1
                        xs.append(vx)
                        ys.append(vy)
                        continue
                    if c == 8:
                        lyr_name = v
                    elif c == 62:
                        aci = int(v)
                    elif c == 70:
                        flags = int(v)
                    idx += 1
                if idx < n:
                    idx += 1
                if len(xs) >= 2:
                    raw_entities.append((etype, lyr_name, aci, list(zip(xs, ys)), bool(flags & 1)))
                continue

            while idx < n and pairs[idx][0] != 0:
                c, v = pairs[idx]
                if c == 8:
                    lyr_name = v
                elif c == 62:
                    try:
                        aci = int(v)
                    except ValueError:
                        pass
                elif c == 70:
                    try:
                        flags = int(v)
                    except ValueError:
                        pass
                elif etype == "LWPOLYLINE" and c == 10:
                    xs.append(float(v))
                elif etype == "LWPOLYLINE" and c == 20:
                    ys.append(float(v))
                elif c in (10, 20, 11, 21, 40, 50, 51):
                    try:
                        data[c] = float(v)
                    except ValueError:
                        pass
                idx += 1

            if etype == "LINE":
                pts = [(data.get(10, 0.0), data.get(20, 0.0)), (data.get(11, 0.0), data.get(21, 0.0))]
                raw_entities.append((etype, lyr_name, aci, pts, False))
            elif etype == "LWPOLYLINE" and len(xs) >= 2:
                pts = list(zip(xs, ys))
                raw_entities.append((etype, lyr_name, aci, pts, bool(flags & 1)))
            elif etype == "CIRCLE":
                cx, cy, r = data.get(10, 0.0), data.get(20, 0.0), max(0.01, data.get(40, 10.0))
                raw_entities.append((etype, lyr_name, aci, [(cx, cy), (r, r)], True))
            elif etype == "ARC":
                cx, cy, r = data.get(10, 0.0), data.get(20, 0.0), max(0.01, data.get(40, 10.0))
                a0 = data.get(50, 0.0)
                a1 = data.get(51, 360.0)
                if a1 <= a0:
                    a1 += 360.0
                steps = max(8, int(round((a1 - a0) / 10.0)))
                pts = [
                    (cx + r * math.cos(math.radians(a0 + (a1 - a0) * k / steps)),
                     cy + r * math.sin(math.radians(a0 + (a1 - a0) * k / steps)))
                    for k in range(steps + 1)
                ]
                raw_entities.append(("POLYLINE", lyr_name, aci, pts, False))
            continue
        idx += 1

    # Compute bounding box in mm so negative coordinates are shifted nicely into positive document space
    all_x: list[float] = []
    all_y: list[float] = []
    for etype, _ln, _aci, pts, _cl in raw_entities:
        if etype == "CIRCLE":
            cx, cy = pts[0]
            r = pts[1][0]
            all_x.extend([cx - r, cx + r])
            all_y.extend([cy - r, cy + r])
        else:
            for x, y in pts:
                all_x.append(x)
                all_y.append(y)

    if not all_x:
        return 800.0, 600.0, [VectorLayer(name="DXF Layer")]

    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    pad_mm = 5.0
    w_px = max(64.0, (max_x - min_x + pad_mm * 2) * mm_to_px)
    h_px = max(64.0, (max_y - min_y + pad_mm * 2) * mm_to_px)

    def _to_doc(x_mm: float, y_mm: float) -> tuple[float, float]:
        return ((x_mm - min_x + pad_mm) * mm_to_px, h_px - (y_mm - min_y + pad_mm) * mm_to_px)

    layers_map: dict[str, VectorLayer] = {}
    for etype, lyr_name, aci, pts, closed in raw_entities:
        vl = layers_map.setdefault(lyr_name, VectorLayer(name=lyr_name))
        style = Style(fill=None, stroke=_hex_from_aci(aci), stroke_width=1.2)
        if etype == "CIRCLE":
            cx, cy = _to_doc(pts[0][0], pts[0][1])
            r_px = pts[1][0] * mm_to_px
            vl.shapes.append(EllipseShape(cx=cx, cy=cy, rx=r_px, ry=r_px, style=style, name="DXF Circle"))
        elif etype == "LINE" and len(pts) == 2:
            x1, y1 = _to_doc(*pts[0])
            x2, y2 = _to_doc(*pts[1])
            vl.shapes.append(LineShape(x1=x1, y1=y1, x2=x2, y2=y2, style=style, name="DXF Line"))
        else:
            dpts = [_to_doc(x, y) for x, y in pts]
            nodes = [Node(x=x, y=y, kind="corner") for x, y in dpts]
            vl.shapes.append(PathShape(subpaths=[SubPath(nodes=nodes, closed=closed)], style=style, name="DXF Path"))

    return w_px, h_px, list(layers_map.values())


# ----------------------------------------------------------------------------
# 3. Pure-Python Vector EPS 3.0 Exporter
# ----------------------------------------------------------------------------
def export_eps_string(
    width_px: float,
    height_px: float,
    layers: list[VectorLayer],
    *,
    dpi: float = 96.0,
) -> str:
    """Export ``VectorLayer``s to clean Encapsulated PostScript (EPSF-3.0) vector commands."""
    scale = 72.0 / max(1.0, float(dpi))  # px -> PostScript points (1/72 inch)
    w_pt = max(1.0, float(width_px) * scale)
    h_pt = max(1.0, float(height_px) * scale)
    h_px = max(1.0, float(height_px))

    out: list[str] = [
        "%!PS-Adobe-3.0 EPSF-3.0",
        f"%%BoundingBox: 0 0 {int(math.ceil(w_pt))} {int(math.ceil(h_pt))}",
        f"%%HiResBoundingBox: 0.0 0.0 {w_pt:.3f} {h_pt:.3f}",
        "%%Creator: LaserCraft Studio",
        "%%EndComments",
        "gsave",
        "1 setlinecap 1 setlinejoin",
    ]

    def _rgb_ps(hex_col: str) -> str:
        c = QColor(hex_col)
        return f"{c.redF():.4f} {c.greenF():.4f} {c.blueF():.4f} setrgbcolor"

    def _emit_shape(shape) -> None:
        if not shape.visible:
            return
        if isinstance(shape, GroupShape):
            for ch in shape.children:
                _emit_shape(ch)
            return
        qpath = shape.path()
        polys = qpath.toSubpathPolygons()
        if not polys:
            return
        out.append("newpath")
        for poly in polys:
            if poly.count() < 2:
                continue
            p0 = poly.at(0)
            out.append(f"{p0.x() * scale:.3f} {(h_px - p0.y()) * scale:.3f} moveto")
            for k in range(1, poly.count()):
                pk = poly.at(k)
                out.append(f"{pk.x() * scale:.3f} {(h_px - pk.y()) * scale:.3f} lineto")
            if poly.isClosed():
                out.append("closepath")
        if shape.style.fill and isinstance(shape.style.fill, str):
            out.append("gsave")
            out.append(_rgb_ps(shape.style.fill))
            out.append("eofill")
            out.append("grestore")
        if shape.style.stroke and isinstance(shape.style.stroke, str):
            out.append(_rgb_ps(shape.style.stroke))
            out.append(f"{max(0.1, float(shape.style.stroke_width) * scale):.3f} setlinewidth")
            out.append("stroke")

    for vl in layers:
        if vl.visible:
            for s in vl.shapes:
                _emit_shape(s)

    out.extend(["grestore", "%%EOF", ""])
    return "\n".join(out)


def export_eps(
    output_path: str,
    width_px: float,
    height_px: float,
    layers: list[VectorLayer],
    *,
    dpi: float = 96.0,
) -> dict[str, int | str]:
    text = export_eps_string(width_px, height_px, layers, dpi=dpi)
    parent = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".lc_eps_", suffix=".eps", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, output_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return {
        "path": output_path,
        "format": "EPS",
        "width": int(round(width_px)),
        "height": int(round(height_px)),
        "bytes": os.path.getsize(output_path),
    }
