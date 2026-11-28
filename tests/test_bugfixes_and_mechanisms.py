"""Comprehensive regression tests for all bugs fixed and mechanisms hardened across LaserCraft Studio."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET

import numpy as np
import pytest
from PIL import Image
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeySequence, QMouseEvent
from PyQt6.QtWidgets import QMessageBox

from lasercraft.ai.manager import ai_photo_to_illustration, ai_vector_assist
from lasercraft.batch.pipeline import BUILTIN_PRESETS, BatchStep, run_batch
from lasercraft.core.controller import DocumentController
from lasercraft.core.document import Document, GroupLayer, RasterLayer, VectorLayer
from lasercraft.core.project import autosave_path_for, load_project, save_project
from lasercraft.core.tasks import CancelToken, call_with_injection
from lasercraft.core.updater import download_update_asset, is_newer_version
from lasercraft.io.formats import ExportOptions, export_image, format_output_name, load_image, preview_export_bytes
from lasercraft.laser.optimizer import OptimizeOptions, _rdp_points, classify_laser_op, optimize_for_laser
from lasercraft.laser.validator import _collinear_overlap, validate_layers
from lasercraft.raster.adjustments import adjust_basic, adjust_threshold, apply_adjustment
from lasercraft.raster.cutout import _render_gradient
from lasercraft.raster.enhance import EnhanceOptions, upscale_and_enhance
from lasercraft.raster.selection import color_range_mask, magic_wand_mask
from lasercraft.raster.transforms import rotate_angle
from lasercraft.ui import preferences, theme
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.ui.tools.raster_tools import BrushTool
from lasercraft.ui.tools.vector_tools import VectorSelectTool
from lasercraft.vector.model import Node, PathShape, RectShape, Style, SubPath
from lasercraft.vector.ops import boolean_op
from lasercraft.vector.svg_io import export_svg, import_svg


def _rgba(w: int = 64, h: int = 64, color=(120, 160, 200, 255)) -> np.ndarray:
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[:, :] = color
    return arr


# ======================================================================
# 1. Core, History, Document, Project, Tasks & Updater
# ======================================================================
def test_dirty_tracking_across_undo_branch_and_eviction(qapp):
    doc = Document.from_image(_rgba(32, 32), name="DirtyTest")
    ctrl = DocumentController(doc, label="Open", max_history_steps=5)
    assert not ctrl.dirty

    with ctrl.edit("Edit 1"):
        doc.name = "Step 1"
    assert ctrl.dirty

    ctrl.mark_saved()
    assert not ctrl.dirty

    # Undo -> dirty, Redo -> clean again
    ctrl.undo()
    assert ctrl.dirty
    ctrl.redo()
    assert not ctrl.dirty

    # Undo and branch a new edit at the same history index -> MUST stay dirty!
    ctrl.undo()
    with ctrl.edit("Branch Edit"):
        doc.name = "Branched"
    assert ctrl.dirty

    # Save, then push more than max_steps edits so the saved entry is evicted
    ctrl.mark_saved()
    assert not ctrl.dirty
    for i in range(6):
        with ctrl.edit(f"Push {i}"):
            doc.name = f"Push {i}"
    while ctrl.history.can_undo():
        ctrl.undo()
    assert ctrl.dirty


def test_set_active_does_not_emit_layers_changed(qapp):
    doc = Document(64, 64, name="ActiveSignal")
    l1 = doc.add_layer(RasterLayer(name="L1", image=_rgba(64, 64)))
    l2 = doc.add_layer(VectorLayer(name="L2"))
    ctrl = DocumentController(doc)

    layers_hits = []
    active_hits = []
    ctrl.layersChanged.connect(lambda: layers_hits.append(1))
    ctrl.activeLayerChanged.connect(lambda lid: active_hits.append(lid))

    ctrl.set_active(l1.id)
    assert active_hits == [l1]
    assert layers_hits == []
    ctrl.set_active(l2.id)
    assert active_hits == [l1, l2]
    assert layers_hits == []


def test_document_effective_visibility_lock_and_cache_isolation(qapp):
    doc = Document(64, 64, name="GroupCascade")
    vl = VectorLayer(name="Cut", shapes=[RectShape(x=5, y=5, w=20, h=20, style=Style(fill=None, stroke="#ff0000"))])
    rl = RasterLayer(name="Photo", image=_rgba(64, 64, (200, 50, 50, 255)))
    grp = GroupLayer(name="Folder", children=[vl, rl], visible=False, locked=True)
    doc.add_layer(grp)

    assert not doc.is_effectively_visible(vl)
    assert doc.is_effectively_locked(vl)
    assert doc.visible_vector_layers(unlocked_only=False) == []

    grp.visible = True
    assert doc.is_effectively_visible(vl)
    assert doc.visible_vector_layers(unlocked_only=False) == [vl]
    assert doc.visible_vector_layers(unlocked_only=True) == []

    # Cache isolation on clone & image replacement
    r1 = rl.rendered()
    cloned = rl.clone()
    assert cloned._cache_src_ref is None
    rl.image = _rgba(64, 64, (10, 220, 30, 255))
    r2 = rl.rendered()
    assert int(r1[0, 0, 0]) == 200 and int(r2[0, 0, 1]) == 220
    assert int(cloned.rendered()[0, 0, 0]) == 200


def test_project_roundtrip_numpy_metadata_and_unique_autosave(qapp, tmp_path):
    doc1 = Document.from_image(_rgba(32, 32), name="Untitled")
    doc2 = Document.from_image(_rgba(32, 32), name="Untitled")
    assert doc1.id != doc2.id
    assert autosave_path_for(f"{doc1.name}_{doc1.id}") != autosave_path_for(f"{doc2.name}_{doc2.id}")

    doc1.metadata = {
        "int_val": np.int64(42),
        "float_val": np.float32(3.5),
        "tags": {"laser", "cut"},
        "raw": b"abc",
    }
    p = str(tmp_path / "np_meta.lcproj")
    save_project(doc1, p)
    loaded = load_project(p)
    assert loaded.metadata["int_val"] == 42
    assert pytest.approx(loaded.metadata["float_val"], abs=1e-4) == 3.5


def test_updater_semver_and_url_security():
    # is_newer_version(latest, current)
    assert is_newer_version("2.10.0", "2.2.1") is True
    assert is_newer_version("2.2.1", "2.2.1") is False
    assert is_newer_version("2.2.1", "2.2.1-beta.1") is True
    assert is_newer_version("2.2.1-rc.1", "2.2.1") is False
    assert is_newer_version("2.2.9", "2.3.0") is False

    with pytest.raises(ValueError):
        download_update_asset("http://github.com/user/repo/releases/download/v1/app.exe", "app.exe")
    with pytest.raises(ValueError):
        download_update_asset("https://evil.example.com/app.exe", "app.exe")
    with pytest.raises(ValueError):
        download_update_asset("https://github.com/user/repo/releases/download/v2/app.exe", "..")


def test_tasks_call_with_injection_kwargs():
    seen = {}

    def fn_with_kwargs(x, **kw):
        seen.update(kw)
        return x * 2

    def fn_with_progress(x, progress=None):
        if progress:
            progress(0.5, "half")
        return x + 1

    tok = CancelToken()
    assert call_with_injection(fn_with_kwargs, (5,), {}, lambda f, t: None, tok) == 10
    assert "progress" not in seen and "token" not in seen

    prog_calls = []
    assert call_with_injection(fn_with_progress, (5,), {}, lambda f, t: prog_calls.append((f, t)), tok) == 6
    assert prog_calls == [(0.5, "half")]


# ======================================================================
# 2. IO, AI & Batch Pipeline
# ======================================================================
def test_format_output_name_and_svg_preview():
    # Unclosed brace, unknown placeholder, Windows-illegal characters must never crash
    name = format_output_name("{name}_{unknown}_{bad:fmt*:?<>|}", stem="my:art", fmt="PNG", width=100, height=200, index=1)
    assert name and all(ch not in name for ch in ':*?"<>|')

    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'
    prev_rgba, nbytes = preview_export_bytes(_rgba(10, 10), ExportOptions(format="SVG"), svg_content=svg)
    assert prev_rgba.shape == (10, 10, 4)
    assert nbytes == len(svg.encode("utf-8"))


def test_exif_orientation_not_double_rotated(tmp_path):
    # Create an asymmetric 40x20 landscape image and tag EXIF Orientation=6 (90° CW -> 20x40 portrait)
    pil = Image.new("RGB", (40, 20), (200, 40, 40))
    exif = pil.getexif()
    exif[274] = 6  # Orientation = Rotate 90 CW
    p = str(tmp_path / "exif_rot.jpg")
    pil.save(p, format="JPEG", exif=exif)

    rgba, _meta = load_image(p)
    assert rgba.shape == (40, 20, 4)  # height=40, width=20 (rotated ONCE, not twice!)


def test_ai_vector_assist_all_styles_and_illustration(qapp):
    from lasercraft.vector.tracing import TraceParams, trace_image

    img = _rgba(64, 64, (255, 255, 255, 255))
    img[16:48, 16:48] = (20, 20, 20, 255)
    for style in ("clean_logo", "minimal_laser", "line_art", "stencil", "multicolor"):
        cleaned, params_dict = ai_vector_assist(img, style=style)
        assert cleaned.shape == img.shape
        assert isinstance(params_dict, dict)
        # Must construct valid TraceParams and trace end-to-end without ValueError!
        layers, svg_str, _stats = trace_image(cleaned, TraceParams(**params_dict))
        assert "<svg" in svg_str and isinstance(layers, list)

    # Colorful image for chunked k-means illustration
    color_img = np.zeros((48, 48, 4), dtype=np.uint8)
    color_img[:, :, 3] = 255
    color_img[:24, :24, :3] = (220, 40, 40)
    color_img[:24, 24:, :3] = (40, 200, 60)
    color_img[24:, :24, :3] = (40, 60, 220)
    color_img[24:, 24:, :3] = (230, 210, 40)
    out = ai_photo_to_illustration(color_img)
    assert out.shape == color_img.shape


def test_batch_presets_and_collision_free_outputs(tmp_path):
    # Test BUILTIN_PRESETS[2] (2x Upscale & Enhance PNG) and [3] (Batch Laser SVG Vectorize)
    src = np.full((64, 64, 4), [240, 240, 240, 255], dtype=np.uint8)
    src[16:48, 16:48] = [30, 80, 180, 255]

    d1 = tmp_path / "sub1"
    d2 = tmp_path / "sub2"
    d1.mkdir()
    d2.mkdir()
    p1 = str(d1 / "logo.png")
    p2 = str(d2 / "logo.png")
    export_image(src, p1, ExportOptions(format="PNG"))
    export_image(src, p2, ExportOptions(format="PNG"))

    out_enh = str(tmp_path / "out_enh")
    preset2 = BUILTIN_PRESETS[2]
    items_enh = run_batch([p1, p2], out_enh, preset2.steps, preset2.export)
    assert all(it.ok for it in items_enh), [it.error for it in items_enh]
    # Must NOT overwrite each other despite identical input basename!
    assert len({it.output_path for it in items_enh}) == 2
    assert all(os.path.isfile(it.output_path) for it in items_enh)

    out_laser = str(tmp_path / "out_laser")
    preset3 = BUILTIN_PRESETS[3]
    items_laser = run_batch([p1], out_laser, preset3.steps, preset3.export)
    assert items_laser[0].ok, items_laser[0].error
    assert os.path.isfile(items_laser[0].output_path)
    assert items_laser[0].output_path.lower().endswith(".svg")


# ======================================================================
# 3. Raster Engine
# ======================================================================
def test_enhance_options_zero_or_none_target_dimensions():
    img = _rgba(40, 30, (120, 140, 160, 255))
    out = upscale_and_enhance(img, EnhanceOptions(preset="photo", scale=2.0, target_width=0, target_height=0))
    assert out.shape == (60, 80, 4)

    doc_out = upscale_and_enhance(img, EnhanceOptions(preset="document", scale=1.0))
    assert doc_out.shape == (30, 40, 4)


def test_adjustments_hue_continuity_adaptive_and_curves():
    img = _rgba(32, 32, (200, 100, 60, 255))
    a = adjust_basic(img, hue=0.0, saturation=30.0)
    b = adjust_basic(img, hue=0.05, saturation=30.0)
    # Continuity around hue=0: max channel diff must be tiny
    assert np.max(np.abs(a.astype(int) - b.astype(int))) <= 2

    # Adaptive threshold: lower threshold value -> brighter (more white), matching global threshold polarity!
    grad = np.zeros((32, 32, 4), dtype=np.uint8)
    grad[:, :, 0] = np.tile(np.linspace(40, 220, 32, dtype=np.uint8), (32, 1))
    grad[:, :, 1] = grad[:, :, 0]
    grad[:, :, 2] = grad[:, :, 0]
    grad[:, :, 3] = 255
    t_low = adjust_threshold(grad, value=50, adaptive=True)
    t_high = adjust_threshold(grad, value=200, adaptive=True)
    assert int(t_low[:, :, 0].mean()) > int(t_high[:, :, 0].mean())

    # Curves via apply_adjustment with "points" key
    mid = _rgba(16, 16, (128, 128, 128, 255))
    lifted = apply_adjustment(mid, "curves", {"points": [(0, 0), (128, 200), (255, 255)]})
    assert int(lifted[0, 0, 0]) > 175


def test_transforms_premult_alpha_and_180_rotation():
    # Pure red square on fully transparent black background -> rotate 45° must have zero dark halo
    canvas = np.zeros((64, 64, 4), dtype=np.uint8)
    canvas[16:48, 16:48] = (255, 0, 0, 255)
    rot45 = rotate_angle(canvas, 45.0, expand=True)
    semi = rot45[(rot45[:, :, 3] > 20) & (rot45[:, :, 3] < 240)]
    assert len(semi) > 0
    assert int(semi[:, 0].min()) >= 245  # pure red, zero black bleed!
    assert int(semi[:, 1].max()) <= 5 and int(semi[:, 2].max()) <= 5

    # Exact 180° rotation keeps exact dimensions and flips pixels cleanly
    asym = np.zeros((20, 30, 4), dtype=np.uint8)
    asym[0, 0] = (10, 20, 30, 255)
    rot180 = rotate_angle(asym, 180.0, expand=True)
    assert rot180.shape == (20, 30, 4)
    assert tuple(rot180[19, 29]) == (10, 20, 30, 255)


def test_magic_wand_transparent_and_gradient_45deg():
    img = np.zeros((32, 32, 4), dtype=np.uint8)  # (0,0,0,0) transparent
    img[10:22, 10:22] = (0, 0, 0, 255)  # opaque black center (identical RGB!)

    # Clicking transparent corner must NOT bleed into opaque black square
    mask = magic_wand_mask(img, (0, 0), tolerance=20)
    assert mask[0, 0] == 255
    assert mask[16, 16] == 0

    # Color range targeting black must NOT select transparent pixels
    cmask = color_range_mask(img, (0, 0, 0), tolerance=15)
    assert cmask[16, 16] == 255
    assert cmask[0, 0] == 0

    # 45° gradient must progress smoothly all the way to the opposite corner
    grad = _render_gradient(64, 64, (255, 0, 0), (0, 0, 255), 45.0, "linear")
    assert int(grad[0, 0, 0]) > 240 and int(grad[63, 63, 2]) > 240
    assert 90 <= int(grad[32, 32, 0]) <= 165 and 90 <= int(grad[32, 32, 2]) <= 165


# ======================================================================
# 4. Vector & Laser Engines
# ======================================================================
def test_boolean_op_evenodd_hole_and_svg_escaping(qapp):
    outer = RectShape(x=0, y=0, w=100, h=100, style=Style(fill="#222222", stroke=None))
    inner = RectShape(x=25, y=25, w=50, h=50, style=Style(fill="#222222", stroke=None))
    diff = boolean_op([outer, inner], "subtract")
    assert diff is not None
    assert diff.style.fill_rule == "evenodd"
    assert len(diff.subpaths) == 2

    # Quotes and XML special chars in names must produce well-formed XML
    vl = VectorLayer(
        name='Cut "Outer" & <Inner>\'s',
        shapes=[RectShape(x=1, y=2, w=30, h=40, name='Box "1" & <2>', style=Style(fill=None, stroke="#ff0000"))],
    )
    svg = export_svg(100, 100, [vl])
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")

    # <line stroke="none"> must stay stroke=None
    _, _, layers = import_svg(
        '<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"><line x1="0" y1="0" x2="20" y2="20" stroke="none"/></svg>',
        is_file=False,
    )
    assert layers and layers[0].shapes[0].style.stroke is None


def test_laser_optimizer_dedup_priority_and_rdp_hairpin(qapp):
    # meta["laser_op"] overrides stroke color
    s_meta = RectShape(x=0, y=0, w=20, h=20, style=Style(fill=None, stroke="#ff0000"), meta={"laser_op": "engrave"})
    assert classify_laser_op(s_meta) == "engrave"

    # Engrave fill overlapping a Cut outline must NOT remove the Cut edge!
    cut_box = RectShape(x=10, y=10, w=40, h=40, style=Style(fill=None, stroke="#ff0000", stroke_width=0.5))
    eng_box = RectShape(x=10, y=10, w=40, h=40, style=Style(fill="#000000", stroke=None))
    vl = VectorLayer(name="Mix", shapes=[eng_box, cut_box])
    out, stats = optimize_for_laser([vl], OptimizeOptions(remove_duplicates=True, join_open_paths=False, order_paths=False, normalize_strokes=False))
    cut_shapes = [s for l in out for s in l.shapes if classify_laser_op(s) == "cut"]
    assert len(cut_shapes) == 1 and len(cut_shapes[0].to_path_shape().subpaths) >= 1

    # _rdp_points must NOT discard a long hairpin spike!
    hairpin = [(0.0, 0.0), (100.0, 0.0), (0.0, 0.0)]
    kept = _rdp_points(hairpin, 0.5)
    assert len(kept) == 3 and kept[1] == (100.0, 0.0)


def test_laser_validator_unstyled_and_path_counts(qapp):
    unstyled = RectShape(x=5, y=5, w=30, h=30, style=Style(fill=None, stroke=None))
    cut_rect = RectShape(x=5, y=5, w=30, h=30, style=Style(fill=None, stroke="#ff0000", stroke_width=0.5))
    vl = VectorLayer(name="V", shapes=[unstyled, cut_rect])
    rep = validate_layers([vl])
    assert rep.total_paths == rep.closed_paths + rep.open_paths
    assert rep.total_paths == 1
    assert rep.counts_by_code.get("duplicate_line", 0) == 0  # unstyled duplicate ignored

    # Symmetric collinear overlap regardless of segment order
    a, b = (0.0, 0.0), (100.0, 0.0)
    c, d = (20.0, 0.0), (40.0, 0.0)
    assert _collinear_overlap(a, b, c, d, 0.5) is not None
    assert _collinear_overlap(c, d, a, b, 0.5) is not None


# ======================================================================
# 5. UI, Interactive Tools, Panels & Main Window
# ======================================================================
def _mouse_evt(kind: QEvent.Type, pt: QPointF, btn=Qt.MouseButton.LeftButton, mods=Qt.KeyboardModifier.NoModifier) -> QMouseEvent:
    buttons = btn if kind != QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton
    return QMouseEvent(kind, pt, pt, btn, buttons, mods)


def test_vector_select_tool_left_top_handle_scaling(qtbot):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    try:
        doc = Document(200, 200, name="ScaleTest")
        rect = RectShape(x=60, y=60, w=40, h=40, style=Style(fill="#ff0000"))
        vl = VectorLayer(name="V", shapes=[rect])
        doc.add_layer(vl)
        ctrl = win.add_document(doc)

        win.canvas.set_selected_shapes([rect.id])
        tool: VectorSelectTool = win._tools["vec_select"]  # type: ignore[assignment]
        win.select_tool("vec_select")

        # Drag left ("lc") handle from x=60 outward to x=40 -> width should GROW from 40 to 60 (NOT flip negative!)
        b0 = rect.bounds()
        tool._mode = "scale"
        tool._handle = "lc"
        tool._start_doc = QPointF(b0.left(), b0.center().y())
        tool._orig_bounds = b0
        tool._orig_transforms = {rect.id: rect.transform}
        pt = QPointF(40.0, b0.center().y())
        tool.mouse_move(pt, _mouse_evt(QEvent.Type.MouseMove, pt))

        b1 = rect.bounds()
        assert b1.width() > 55.0
        assert abs(b1.left() - 40.0) < 1.5
        assert abs(b1.right() - 100.0) < 1.5
        tool._mode = None
        ctrl.mark_saved()
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_brush_tool_porter_duff_alpha_and_selection_clip(qtbot):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    try:
        transparent = np.zeros((64, 64, 4), dtype=np.uint8)
        doc = Document.from_image(transparent, name="BrushTest")
        # Restrict selection to right half only (x >= 32)
        sel = np.zeros((64, 64), dtype=np.uint8)
        sel[:, 32:] = 255
        doc.selection = sel
        ctrl = win.add_document(doc)

        # Also verify Eyedropper -> BrushTool color sync sets a valid hex string!
        win._on_eyedropper_sampled("#ff0000")
        brush: BrushTool = win._tools["brush"]  # type: ignore[assignment]
        win.select_tool("brush")
        assert brush.color == "#ff0000"
        brush.size = 16
        brush.hardness = 100
        brush.opacity = 50

        # Paint across the selection boundary (x=20 -> x=44), dragging back and forth on same stroke
        p1, p2, p3 = QPointF(20, 32), QPointF(44, 32), QPointF(40, 32)
        brush.mouse_press(p1, _mouse_evt(QEvent.Type.MouseButtonPress, p1))
        brush.mouse_move(p2, _mouse_evt(QEvent.Type.MouseMove, p2))
        brush.mouse_move(p3, _mouse_evt(QEvent.Type.MouseMove, p3))
        brush.mouse_release(p3, _mouse_evt(QEvent.Type.MouseButtonRelease, p3))

        arr = doc.active_raster().image
        # Left of selection must remain completely untouched
        assert int(arr[32, 20, 3]) == 0
        # Inside selection: pure red (ZERO dark fringe!), alpha ~128 (non-compounding within same stroke!)
        px = arr[32, 42]
        assert int(px[0]) >= 250 and int(px[1]) == 0 and int(px[2]) == 0
        assert 120 <= int(px[3]) <= 135
        ctrl.mark_saved()
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_layers_panel_preserves_multiselect_and_fixed_panels(qtbot):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    try:
        img = _rgba(48, 48, (180, 90, 40, 255))
        doc = Document.from_image(img, name="PanelTest")
        vl = VectorLayer(name="Cut", shapes=[RectShape(x=5, y=5, w=20, h=20, style=Style(fill=None, stroke="#ff0000"))])
        doc.add_layer(vl)
        ctrl = win.add_document(doc)

        # LayersPanel multi-select preserved when set_active runs
        tree = win.layers_panel.tree
        assert tree.topLevelItemCount() == 2
        tree.topLevelItem(0).setSelected(True)
        tree.topLevelItem(1).setSelected(True)
        ctrl.set_active(doc.layers[0].id)
        assert len(tree.selectedItems()) == 2

        # LaserPanel._run_optimize() used to crash with TypeError on OptimizeOptions kwargs
        win.laser_panel._run_optimize()
        assert "Optimized" in win.laser_panel.lbl_summary.text()

        # CutoutPanel._apply_bg_replace() used to crash with TypeError on BackgroundOptions kwargs
        ctrl.set_active(doc.layers[0].id)
        win.cutout_panel.cmb_bg.setCurrentIndex(win.cutout_panel.cmb_bg.findData("solid"))
        win.cutout_panel._apply_bg_replace()
        win.cutout_panel.cmb_bg.setCurrentIndex(win.cutout_panel.cmb_bg.findData("gradient"))
        win.cutout_panel._apply_bg_replace()

        # EnhancePanel custom target size fields are disabled unless Custom scale (0.0) is selected
        assert float(win.enhance_panel.cmb_scale.currentData()) != 0.0
        assert not win.enhance_panel._custom_size_row.isEnabled()
        win.enhance_panel.cmb_scale.setCurrentIndex(win.enhance_panel.cmb_scale.findData(0.0))
        assert win.enhance_panel._custom_size_row.isEnabled()
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_main_window_shortcuts_tab_reorder_atomic_align_and_dirty_close(qtbot, monkeypatch):
    win = LaserCraftWindow()
    qtbot.addWidget(win)

    # Verify Ctrl+K is registered exactly ONCE across QActions and QShortcuts
    from PyQt6.QtGui import QAction, QShortcut

    ctrl_k = QKeySequence("Ctrl+K")
    k_actions = [a for a in win.findChildren(QAction) if a.shortcut() == ctrl_k]
    k_shortcuts = [s for s in win.findChildren(QShortcut) if s.key() == ctrl_k]
    assert len(k_actions) + len(k_shortcuts) == 1

    # Add two docs and move tab 0 -> 1: controllers list MUST reorder in lockstep
    d1 = Document(100, 100, name="DocA")
    r1 = RectShape(x=5, y=5, w=20, h=20, style=Style(fill="#ff0000"))
    d1.add_layer(VectorLayer(name="V", shapes=[r1]))
    d2 = Document(120, 120, name="DocB")
    c1 = win.add_document(d1)
    c2 = win.add_document(d2)
    assert win.controllers == [c1, c2]
    win.doc_tabs.moveTab(0, 1)
    assert win.controllers == [c2, c1]

    # Align center quick action must create EXACTLY ONE undo history step
    win.doc_tabs.setCurrentIndex(1)  # d1
    win.canvas.set_selected_shapes([r1.id])
    before_idx = c1.history.index
    win._on_canvas_quick_action("align_center")
    assert c1.history.index == before_idx + 1
    b = r1.bounds()
    assert abs(b.center().x() - 50.0) < 1.0 and abs(b.center().y() - 50.0) < 1.0

    # Dirty closeEvent prompts and respects Cancel!
    prompts = []

    def _cancel_prompt(*args, **kwargs):
        prompts.append(args)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", _cancel_prompt)
    assert c1.dirty
    win.close()
    assert len(prompts) == 1
    assert win.controllers == [c2, c1]  # not closed!

    # Now mark clean and close cleanly
    c1.mark_saved()
    c2.mark_saved()
    win.close()
