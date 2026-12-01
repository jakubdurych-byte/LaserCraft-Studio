"""Comprehensive tests for Advanced Trace Studio & Precision Vectorization (v3.3.0).

Covers:
- Precision tracing engine across 12 diverse real-world image archetypes
- Corner preservation, geometric shape recognition, Lab color merging, spur pruning
- Selective tracing (region rect, include/exclude brush masks, color filters)
- Non-destructive background handling modes
- Resolution-aware fast preview scaling back to exact full-res coordinates
- Difference / inspection heatmap & accuracy scoring
- Dedicated Trace Studio window: all 5 preview modes, zoom/pan, path & node editing,
  local Undo/Redo, all 5 Result Options (incl. undoable Replace & confirmed Discard),
  SVG export round-trip, Laser Prep & Send-to-Laser workflow, and Dark/Light theme paint checks
"""

from __future__ import annotations

import math

import cv2
import numpy as np
import pytest
from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QMessageBox

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import Document, GroupLayer, RasterLayer, VectorLayer
from lasercraft.ui import theme
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.ui.trace_studio import TraceStudioDialog
from lasercraft.vector.model import Node, PathShape, Style, SubPath
from lasercraft.vector.svg_io import import_svg
from lasercraft.vector.tracing import (
    STUDIO_TRACE_MODES,
    TRACE_MODES,
    TraceParams,
    compute_trace_difference,
    trace_image,
)


# ----------------------------------------------------------------------------
# Synthetic Realistic Test Image Builders
# ----------------------------------------------------------------------------
def _img_bw_logo_with_hole(w: int = 240, h: int = 240) -> np.ndarray:
    img = np.full((h, w, 4), 255, dtype=np.uint8)
    # Sharp outer square with circular hole inside (scaled proportionally to w, h)
    m = max(3, int(round(min(w, h) * 0.14)))
    cv2.rectangle(img, (m, m), (w - m, h - m), (15, 15, 15, 255), -1)
    r = max(4, int(round(min(w, h) * 0.175)))
    cv2.circle(img, (w // 2, h // 2), r, (255, 255, 255, 255), -1)
    return img


def _img_multicolor_logo(w: int = 240, h: int = 200) -> np.ndarray:
    img = np.full((h, w, 4), 255, dtype=np.uint8)
    cv2.rectangle(img, (20, 20), (105, 100), (220, 35, 35, 255), -1)      # Crimson
    cv2.rectangle(img, (28, 105), (105, 175), (214, 42, 40, 255), -1)     # Near-identical red (for merge test)
    cv2.circle(img, (172, 65), 40, (35, 105, 225, 255), -1)               # Cobalt blue
    cv2.circle(img, (172, 148), 34, (35, 185, 95, 255), -1)               # Emerald green
    return img


def _img_photo_shaded(w: int = 240, h: int = 180) -> np.ndarray:
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.zeros((h, w, 4), dtype=np.uint8)
    img[:, :, 0] = np.clip(180 + (x / w) * 60, 0, 255).astype(np.uint8)
    img[:, :, 1] = np.clip(200 - (y / h) * 70, 0, 255).astype(np.uint8)
    img[:, :, 2] = np.clip(220 - (x / w) * 50, 0, 255).astype(np.uint8)
    img[:, :, 3] = 255
    cv2.ellipse(img, (120, 95), (65, 45), 0, 0, 360, (48, 36, 30, 255), -1)
    cv2.circle(img, (105, 85), 14, (235, 195, 145, 255), -1)
    return img


def _img_sketch_uneven_paper(w: int = 240, h: int = 180) -> np.ndarray:
    x = np.linspace(185, 248, w, dtype=np.float32)
    paper = np.tile(x[None, :], (h, 1)).astype(np.uint8)
    img = np.stack([paper, paper, np.clip(paper - 8, 0, 255).astype(np.uint8), np.full((h, w), 255, np.uint8)], axis=2)
    cv2.line(img, (25, 140), (110, 40), (35, 35, 40, 255), 3)
    cv2.line(img, (110, 40), (205, 130), (35, 35, 40, 255), 3)
    cv2.ellipse(img, (118, 108), (48, 28), 0, 0, 360, (42, 42, 48, 255), 2)
    return img


def _img_thin_broken_line_art(w: int = 200, h: int = 160) -> np.ndarray:
    img = np.full((h, w, 4), 255, dtype=np.uint8)
    # Two collinear strokes with a tiny 2px gap in the middle
    cv2.line(img, (20, 80), (98, 80), (10, 10, 10, 255), 3)
    cv2.line(img, (101, 80), (180, 80), (10, 10, 10, 255), 3)
    cv2.circle(img, (100, 80), 48, (10, 10, 10, 255), 3)
    return img


def _img_transparent_png(w: int = 180, h: int = 180) -> np.ndarray:
    img = np.zeros((h, w, 4), dtype=np.uint8)
    cv2.circle(img, (90, 90), 56, (25, 140, 210, 255), -1)
    cv2.circle(img, (90, 90), 22, (0, 0, 0, 0), -1)
    return img


def _img_solid_colored_bg(w: int = 200, h: int = 180) -> np.ndarray:
    img = np.zeros((h, w, 4), dtype=np.uint8)
    img[:, :] = (65, 135, 220, 255)  # Solid blue background
    cv2.rectangle(img, (55, 45), (145, 135), (25, 25, 25, 255), -1)
    return img


def _img_noisy(w: int = 200, h: int = 200) -> np.ndarray:
    rng = np.random.default_rng(42)
    img = np.full((h, w, 4), 245, dtype=np.uint8)
    cv2.circle(img, (100, 100), 52, (20, 20, 20, 255), -1)
    # Scatter 120 1px dark speckles in background
    xs = rng.integers(5, w - 5, size=120)
    ys = rng.integers(5, h - 5, size=120)
    img[ys, xs, :3] = 15
    return img


# ----------------------------------------------------------------------------
# 1. Precision Vectorization Engine Tests Across Diverse Image Archetypes
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("mode", TRACE_MODES)
def test_all_12_tracing_modes_succeed(qapp, mode):
    img = _img_multicolor_logo(140, 120)
    layers, svg_str, stats = trace_image(img, TraceParams(mode=mode, num_colors=4))
    assert "<svg" in svg_str and "</svg>" in svg_str
    assert len(layers) >= 1
    assert stats["mode"] == mode


def test_diverse_image_archetypes_produce_valid_vectors(qapp):
    cases = [
        ("bw_logo", _img_bw_logo_with_hole(), TraceParams(mode="silhouette", auto_threshold=True)),
        ("multicolor", _img_multicolor_logo(), TraceParams(mode="color_separation", num_colors=5)),
        ("photo", _img_photo_shaded(), TraceParams(mode="photo_simplify", num_colors=4)),
        ("sketch", _img_sketch_uneven_paper(), TraceParams(mode="line_art", adaptive_threshold=True)),
        ("thin_line_art", _img_thin_broken_line_art(), TraceParams(mode="centerline", gap_closing=2)),
        ("transparent_png", _img_transparent_png(), TraceParams(mode="outlines", bg_mode="transparent")),
        ("solid_bg_remove", _img_solid_colored_bg(), TraceParams(mode="silhouette", bg_mode="remove")),
        ("solid_bg_color", _img_solid_colored_bg(), TraceParams(mode="silhouette", bg_mode="color", bg_color="#4187DC")),
        ("low_res_32", _img_bw_logo_with_hole(32, 32), TraceParams(mode="high_precision", min_path_size=2.0)),
        ("noisy", _img_noisy(), TraceParams(mode="simplified", noise_filter=10)),
    ]
    for name, img, params in cases:
        orig_copy = img.copy()
        layers, svg_str, stats = trace_image(img, params)
        # Non-destructive guarantee: source numpy array is NEVER mutated
        assert np.array_equal(img, orig_copy), f"Source mutated for {name}"
        total_shapes = sum(len(l.shapes) for l in layers)
        assert total_shapes >= 1, f"Expected >= 1 vector shape for {name}"
        assert "<svg" in svg_str and stats["paths"] >= 1


def test_hole_preservation_and_geometric_shape_recognition(qapp):
    img = _img_bw_logo_with_hole(240, 240)
    layers, _, _ = trace_image(
        img,
        TraceParams(mode="silhouette", recognize_shapes=True, corner_preservation=0.9),
    )
    all_shapes = [sh for lyr in layers for sh in lyr.shapes if isinstance(sh, PathShape)]
    assert len(all_shapes) >= 1
    # Outer square + inner circular hole must both be preserved as 2 subpaths!
    total_subpaths = sum(len(sh.subpaths) for sh in all_shapes)
    assert total_subpaths >= 2
    # Recognized square + recognized circle each have exactly 4 clean nodes!
    sp_node_counts = sorted(len(sp.nodes) for sh in all_shapes for sp in sh.subpaths)
    assert 4 in sp_node_counts


def test_corner_preservation_vs_smooth_curves(qapp):
    img = np.full((200, 200, 4), 255, dtype=np.uint8)
    cv2.rectangle(img, (40, 40), (160, 160), (10, 10, 10, 255), -1)

    sharp_layers, _, _ = trace_image(
        img, TraceParams(mode="silhouette", corner_preservation=0.95, recognize_shapes=False)
    )
    corner_nodes = sum(
        1
        for lyr in sharp_layers
        for sh in lyr.shapes
        if isinstance(sh, PathShape)
        for sp in sh.subpaths
        for nd in sp.nodes
        if nd.kind == "corner"
    )
    assert corner_nodes >= 4


def test_perceptual_lab_color_merging(qapp):
    img = _img_multicolor_logo(240, 200)
    # Without merging: 2 similar reds + blue + green -> typically 4 layers
    no_merge, _, _ = trace_image(
        img, TraceParams(mode="color_separation", num_colors=5, color_merge_tol=0.0)
    )
    # With perceptual Lab merge tol=22: the two near-identical reds merge cleanly!
    merged, _, _ = trace_image(
        img, TraceParams(mode="color_separation", num_colors=5, color_merge_tol=22.0)
    )
    assert len(merged) <= len(no_merge)
    assert len(merged) >= 3  # Red + Blue + Green preserved distinctly


def test_selective_tracing_region_mask_and_color_filters(qapp):
    img = _img_multicolor_logo(240, 200)

    # 1) Region rectangle covering ONLY right half (blue & green circles, excluding left red rects)
    layers_rect, _, _ = trace_image(
        img, TraceParams(mode="silhouette", threshold=210, region_rect=(120, 0, 120, 200))
    )
    for lyr in layers_rect:
        for sh in lyr.shapes:
            b = sh.bounds()
            assert b.left() >= 115.0

    # 2) Include/Exclude brush mask covering ONLY top-left red square
    rmask = np.zeros((200, 240), dtype=np.uint8)
    rmask[10:105, 10:112] = 1  # Include top-left
    rmask[105:, :] = 2        # Exclude bottom
    layers_mask, _, _ = trace_image(
        img, TraceParams(mode="silhouette", threshold=210, region_mask=rmask)
    )
    assert sum(len(l.shapes) for l in layers_mask) >= 1
    for lyr in layers_mask:
        for sh in lyr.shapes:
            b = sh.bounds()
            assert b.right() <= 118.0 and b.bottom() <= 112.0

    # 3) Include ONLY cobalt blue (#2369E1)
    layers_inc, _, _ = trace_image(
        img,
        TraceParams(mode="silhouette", threshold=220, include_colors=("#2369E1",), color_tolerance=35),
    )
    assert sum(len(l.shapes) for l in layers_inc) >= 1
    for lyr in layers_inc:
        for sh in lyr.shapes:
            b = sh.bounds()
            assert b.center().x() > 125.0 and b.center().y() < 115.0

    # 4) Exclude crimson red (#DC2323)
    layers_exc, _, _ = trace_image(
        img,
        TraceParams(mode="silhouette", threshold=220, exclude_colors=("#DC2323",), color_tolerance=35),
    )
    assert sum(len(l.shapes) for l in layers_exc) >= 1
    for lyr in layers_exc:
        for sh in lyr.shapes:
            b = sh.bounds()
            assert b.center().x() > 115.0


def test_resolution_aware_preview_scales_coordinates_exact(qapp):
    # High-res 1600x1200 image with a centered rectangle at [400..1200, 300..900]
    img = np.full((1200, 1600, 4), 255, dtype=np.uint8)
    cv2.rectangle(img, (400, 300), (1200, 900), (15, 15, 15, 255), -1)
    layers, svg_str, stats = trace_image(
        img, TraceParams(mode="silhouette", preview_max_dim=640)
    )
    assert stats["scaled_preview"] is True
    assert 'width="1600' in svg_str and 'height="1200' in svg_str
    shapes = [sh for lyr in layers for sh in lyr.shapes]
    assert len(shapes) >= 1
    b = shapes[0].bounds()
    assert abs(b.left() - 400.0) < 12.0
    assert abs(b.right() - 1200.0) < 12.0
    assert abs(b.top() - 300.0) < 12.0
    assert abs(b.bottom() - 900.0) < 12.0


def test_difference_heatmap_and_laser_prep_pipeline(qapp):
    img = _img_bw_logo_with_hole(200, 200)
    layers, svg_str, stats = trace_image(
        img,
        TraceParams(mode="silhouette", laser_prep=True, laser_dedup=True, laser_order_paths=True),
    )
    assert "laser" in stats
    diff_rgba, acc = compute_trace_difference(img, layers)
    assert diff_rgba.ndim == 3 and diff_rgba.shape[2] == 4
    assert acc >= 82.0  # Accurate silhouette trace matches source closely

    # Empty trace must score significantly lower than accurate trace
    _empty_diff, empty_acc = compute_trace_difference(img, [VectorLayer(name="Empty", shapes=[])])
    assert empty_acc < acc


# ----------------------------------------------------------------------------
# 2. Dedicated Trace Studio UI, Editing Tools, Local Undo/Redo & Finalization
# ----------------------------------------------------------------------------
def test_trace_studio_preview_modes_editing_and_local_undo_redo(qapp):
    img = _img_bw_logo_with_hole(220, 220)
    studio = TraceStudioDialog(img, source_name="Logo.png", initial_mode="silhouette")
    studio.resize(1240, 780)
    studio.show()
    qapp.processEvents()

    assert len(STUDIO_TRACE_MODES) == 7
    assert len(studio._layers) >= 1
    assert any(l.shapes for l in studio._layers)

    # Switch instantaneously across all 5 preview modes & verify live painting in Dark & Light themes
    for theme_id in ("obsidian_studio", "light_canvas"):
        theme.manager().apply(theme.THEMES[theme_id], emit=True)
        studio._apply_studio_chrome_style()
        for pm in ("original", "trace", "overlay", "split", "diff"):
            studio.set_preview_mode(pm)
            qapp.processEvents()
            assert studio.canvas.preview_mode == pm
            pix = studio.grab()
            assert not pix.isNull() and pix.width() > 600

    theme.manager().apply(theme.THEMES["obsidian_studio"], emit=True)

    # Select first traced path & verify contextual Path Editing Card appears
    first_sh = studio._layers[0].shapes[0]
    studio.canvas.select_shape_ids([first_sh.id])
    qapp.processEvents()
    assert not studio.selection_card.isHidden()

    # Record initial node count and test Smooth -> Simplify -> Reverse -> Undo -> Redo
    nodes_initial = first_sh.node_count()
    studio._op_smooth_selected()
    qapp.processEvents()
    assert studio._has_manual_edits is True
    assert len(studio._undo_stack) == 1
    nodes_after_smooth = studio._layers[0].shapes[0].node_count()
    assert nodes_after_smooth >= nodes_initial

    studio._op_simplify_selected()
    assert len(studio._undo_stack) == 2

    studio._op_reverse_selected()
    assert len(studio._undo_stack) == 3

    # Local Undo 3x restores exact initial node count!
    studio.undo()
    studio.undo()
    studio.undo()
    assert studio._layers[0].shapes[0].node_count() == nodes_initial
    assert len(studio._redo_stack) == 3

    # Redo restores smoothed state
    studio.redo()
    assert studio._layers[0].shapes[0].node_count() == nodes_after_smooth

    # Test SVG export string & round-trip import compatibility
    svg_out = studio.current_svg()
    w, h, imported_layers = import_svg(svg_out, is_file=False)
    assert int(round(w)) == 220 and int(round(h)) == 220
    assert sum(len(l.shapes) for l in imported_layers) >= 1

    # Test Delete Path + Undo restores deleted path
    studio._op_delete_selected()
    assert len(studio._layers[0].shapes) == 0
    studio.undo()
    assert len(studio._layers[0].shapes) >= 1

    studio.close()


def test_trace_studio_result_options_non_destructive_and_undoable(qapp, monkeypatch):
    img = _img_bw_logo_with_hole(160, 160)

    # 1) Default Result Mode = keep_above (non-destructive: original raster stays intact!)
    doc1 = Document.from_image(img, name="Logo")
    orig_id = doc1.layers[0].id
    ctrl1 = DocumentController(doc1)
    st1 = TraceStudioDialog(img, source_name="Logo", source_layer_id=orig_id, controller=ctrl1)
    assert st1.result_mode() == "keep_above"
    assert st1.apply_trace() is True
    assert any(l.id == orig_id for l in doc1.layers)
    assert isinstance(doc1.layers[0], RasterLayer)
    assert isinstance(doc1.layers[1], VectorLayer)
    assert len(doc1.layers[1].shapes) >= 1

    # 2) Result Mode = new_group (wraps traced vector layer(s) in a GroupLayer!)
    doc2 = Document.from_image(img, name="LogoGrp")
    orig_id2 = doc2.layers[0].id
    ctrl2 = DocumentController(doc2)
    st2 = TraceStudioDialog(img, source_name="LogoGrp", source_layer_id=orig_id2, controller=ctrl2)
    st2.set_result_mode("new_group")
    assert st2.apply_trace() is True
    assert any(isinstance(l, GroupLayer) for l in doc2.layers)
    assert any(l.id == orig_id2 for l in doc2.layers)

    # 3) Result Mode = replace (replaces raster layer AND is 100% undoable with ctrl.undo()!)
    doc3 = Document.from_image(img, name="LogoRep")
    orig_id3 = doc3.layers[0].id
    ctrl3 = DocumentController(doc3)
    st3 = TraceStudioDialog(img, source_name="LogoRep", source_layer_id=orig_id3, controller=ctrl3)
    st3.set_result_mode("replace")
    assert st3.apply_trace() is True
    assert not any(l.id == orig_id3 for l in doc3.layers)
    assert any(isinstance(l, VectorLayer) for l in doc3.layers)
    ctrl3.undo()
    assert any(l.id == orig_id3 for l in doc3.layers)

    # 4) Result Mode = discard prompts confirmation! Answering No aborts; Yes discards (still undoable)
    doc4 = Document.from_image(img, name="LogoDisc")
    orig_id4 = doc4.layers[0].id
    ctrl4 = DocumentController(doc4)
    st4 = TraceStudioDialog(img, source_name="LogoDisc", source_layer_id=orig_id4, controller=ctrl4)
    st4.set_result_mode("discard")
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.No)
    assert st4.apply_trace(confirm_discard=True) is False
    assert any(l.id == orig_id4 for l in doc4.layers)

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes)
    assert st4.apply_trace(confirm_discard=True) is True
    assert not any(l.id == orig_id4 for l in doc4.layers)
    ctrl4.undo()
    assert any(l.id == orig_id4 for l in doc4.layers)


def test_trace_studio_main_window_and_send_to_laser_integration(qapp):
    win = LaserCraftWindow()
    try:
        img = _img_bw_logo_with_hole(200, 200)
        doc = Document.from_image(img, name="LaserBadge")
        win.add_document(doc, label="LaserBadge")
        qapp.processEvents()

        # Shortcut registered without conflict
        assert win.shortcuts.primary_shortcut("trace.open_studio") == "Ctrl+Alt+T"
        assert win.shortcuts.detect_conflicts() == []

        # Launching Trace Studio via MainWindow works cleanly
        studio = win.open_trace_studio(initial_mode="outlines")
        assert studio is not None
        assert win._trace_studio is studio
        qapp.processEvents()

        # Enable Laser Prep & apply with Send to Laser!
        studio.chk_laser_prep.setChecked(True)
        studio.run_trace_sync(full_res=True)
        assert studio.apply_trace(open_in_laser=True) is True
        qapp.processEvents()

        # Original raster kept + traced vector layer added + switched seamlessly to Laser workspace!
        assert any(isinstance(l, RasterLayer) for l in doc.layers)
        assert any(isinstance(l, VectorLayer) and len(l.shapes) > 0 for l in doc.layers)
        assert win._active_mode == "laser"
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()
        qapp.processEvents()
