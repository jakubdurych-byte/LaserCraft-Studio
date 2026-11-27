"""Tests for Vector Studio, SVG I/O, Node/Path Ops, Tracing & Laser Validation/Optimization."""

from __future__ import annotations

import numpy as np
import pytest

from lasercraft.core.document import VectorLayer
from lasercraft.laser.optimizer import (
    LASER_PRESETS,
    OptimizeOptions,
    optimize_for_laser,
    prepare_raster_for_engraving,
    render_cut_engrave_preview,
    separate_by_color,
)
from lasercraft.laser.validator import validate_layers
from lasercraft.vector.model import EllipseShape, LineShape, Node, PathShape, RectShape, Style, SubPath
from lasercraft.vector.ops import (
    align_shapes,
    boolean_op,
    convert_node_kind,
    delete_node,
    distribute_shapes,
    insert_node_on_segment,
    mirror_shapes,
    simplify_path,
    split_subpath_at_node,
)
from lasercraft.vector.svg_io import export_svg, import_svg
from lasercraft.vector.tracing import TraceParams, magic_wand_trace, trace_image


def test_svg_roundtrip_and_laser_export(qapp):
    vl = VectorLayer(name="CutLayer", shapes=[
        RectShape(x=10, y=10, w=50, h=30, rx=5, ry=5, style=Style(fill=None, stroke="#ff0000", stroke_width=1.0)),
        EllipseShape(cx=80, cy=40, rx=20, ry=15, style=Style(fill="#000000", stroke=None)),
    ])
    svg = export_svg(200, 100, [vl], laser_friendly=False)
    assert "<svg" in svg and "<rect" in svg
    w, h, layers = import_svg(svg, is_file=False)
    assert w == 200 and h == 100
    assert sum(len(l.shapes) for l in layers) == 2

    laser_svg = export_svg(200, 100, [vl], laser_friendly=True)
    assert "<path" in laser_svg


def test_vector_node_and_boolean_ops(qapp):
    p = PathShape(
        subpaths=[SubPath([Node(0, 0), Node(100, 0), Node(100, 100), Node(0, 100)], closed=True)],
        style=Style(fill="#0000ff"),
    )
    idx = insert_node_on_segment(p, 0, 0, 0.5)
    assert len(p.subpaths[0].nodes) == 5
    convert_node_kind(p, 0, idx, "smooth")
    assert p.subpaths[0].nodes[idx].kind == "smooth"
    delete_node(p, 0, idx)
    assert len(p.subpaths[0].nodes) == 4
    split_subpath_at_node(p, 0, 1)
    assert not p.subpaths[0].closed

    r1 = RectShape(x=0, y=0, w=50, h=50)
    r2 = RectShape(x=25, y=25, w=50, h=50)
    r3 = RectShape(x=100, y=0, w=20, h=20)
    for op in ("union", "subtract", "intersect", "xor"):
        res = boolean_op([r1, r2], op)
        assert isinstance(res, PathShape)
    align_shapes([r1, r2, r3], "left")
    distribute_shapes([r1, r2, r3], "h")
    mirror_shapes([r1], horizontal=True)
    assert simplify_path(p, 1.0).node_count() >= 2


@pytest.mark.parametrize("mode", [
    "silhouette", "outlines", "edges", "centerline", "color_separation", "multicolor", "sketch", "logo", "photo_simplify",
])
def test_all_tracing_modes(qapp, mode):
    img = np.full((64, 64, 4), 255, dtype=np.uint8)
    img[12:52, 12:52, :3] = [20, 20, 20]
    img[22:42, 22:42, :3] = [200, 40, 40]
    layers, svg_str, stats = trace_image(img, TraceParams(mode=mode, num_colors=3))
    assert "<svg" in svg_str
    assert isinstance(layers, list) and isinstance(stats, dict)


def test_magic_wand_trace(qapp):
    img = np.full((64, 64, 4), 255, dtype=np.uint8)
    img[16:48, 16:48, :3] = [10, 10, 10]
    shape = magic_wand_trace(img, (32, 32), tolerance=25)
    assert shape is not None and shape.node_count() >= 3


def test_laser_validator_and_optimizer(qapp):
    # Create duplicate lines + open path + self-intersection
    l1 = LineShape(x1=10, y1=10, x2=90, y2=10, style=Style(fill=None, stroke="#ff0000", stroke_width=2.0))
    l2 = LineShape(x1=90, y1=10, x2=10, y2=10, style=Style(fill=None, stroke="#ff0000", stroke_width=2.0))
    bowtie = PathShape(
        subpaths=[SubPath([Node(10, 40), Node(60, 80), Node(60, 40), Node(10, 80)], closed=True)],
        style=Style(fill=None, stroke="#0000ff", stroke_width=1.0),
    )
    vl = VectorLayer(name="Laser", shapes=[l1, l2, bowtie])
    rep = validate_layers([vl])
    codes = {i.code for i in rep.issues}
    assert "duplicate_line" in codes
    assert "self_intersection" in codes

    opt_layers, stats = optimize_for_laser([vl], OptimizeOptions(remove_duplicates=True, order_paths=True))
    assert stats["removed_duplicates"] >= 1
    sep = separate_by_color(opt_layers)
    assert len(sep) >= 1
    assert len(LASER_PRESETS) >= 4

    preview = render_cut_engrave_preview(120, 100, opt_layers)
    assert preview.shape == (100, 120, 4)

    img = np.full((40, 40, 4), 160, dtype=np.uint8)
    for m in ("threshold", "adaptive", "floyd_steinberg", "jarvis", "bayer", "line_art"):
        assert prepare_raster_for_engraving(img, method=m).shape == (40, 40, 4)
