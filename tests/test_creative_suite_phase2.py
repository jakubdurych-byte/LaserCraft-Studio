"""Phase 2 tests: Unified .lcproj v2, DXF/EPS/Vector-PDF exporters, DXF import & ExportWorkspace."""

from __future__ import annotations

import os

import numpy as np
import pytest

from lasercraft.core.document import Document, RasterLayer, VectorLayer
from lasercraft.core.project import load_project, save_project
from lasercraft.io.formats import ExportOptions, export_image, format_capabilities
from lasercraft.ui import preferences, theme
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.vector.exporters import export_dxf, export_eps, export_vector_pdf, import_dxf
from lasercraft.vector.model import EllipseShape, LineShape, RectShape, Style


@pytest.fixture()
def isolated_p2_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LASERCRAFT_CONFIG_DIR", str(tmp_path))
    theme._manager_instance = None
    preferences._prefs_mgr = None
    yield tmp_path
    theme._manager_instance = None
    preferences._prefs_mgr = None


def test_unified_project_v2_roundtrip(tmp_path):
    img = np.full((64, 80, 4), (40, 120, 200, 255), dtype=np.uint8)
    doc = Document.from_image(img, name="UnifiedProject")
    vl = VectorLayer(name="Cut", shapes=[RectShape(x=5, y=5, w=50, h=40, style=Style(fill=None, stroke="#ef4444", stroke_width=1.0))])
    doc.add_layer(vl)
    doc.active_mode = "laser"
    doc.settings["laser_material"] = "acrylic_3mm"
    doc.motion_data = {"fps": 30, "duration": 4.0, "tracks": [{"layer_id": vl.id, "prop": "x", "keys": [[0.0, 0.0], [2.0, 120.0]]}]}
    doc.video_data = {"fps": 30, "tracks": [{"name": "V1", "clips": []}]}

    proj_path = str(tmp_path / "unified.lcproj")
    save_project(doc, proj_path)
    loaded = load_project(proj_path)

    assert loaded.active_mode == "laser"
    assert loaded.settings["laser_material"] == "acrylic_3mm"
    assert loaded.motion_data["fps"] == 30
    assert loaded.motion_data["tracks"][0]["keys"][1] == [2.0, 120.0]
    assert loaded.video_data["tracks"][0]["name"] == "V1"
    assert len(loaded.layers) == 2


def test_vector_dxf_eps_pdf_and_raster_options(qtbot, tmp_path):
    rgba = np.full((120, 160, 4), (20, 60, 90, 180), dtype=np.uint8)
    vl = VectorLayer(
        name="Fabrication",
        shapes=[
            RectShape(x=10, y=10, w=100, h=70, style=Style(fill="#f59e0b", stroke="#ef4444", stroke_width=1.5)),
            EllipseShape(cx=80, cy=60, rx=20, ry=20, style=Style(fill=None, stroke="#38bdf8", stroke_width=1.0)),
            LineShape(x1=5, y1=5, x2=150, y2=110, style=Style(fill=None, stroke="#a855f7", stroke_width=1.0)),
        ],
    )

    # 1. DXF export + round-trip import
    dxf_path = str(tmp_path / "part.dxf")
    res_dxf = export_dxf(dxf_path, 160, 120, [vl], dpi=96.0)
    assert res_dxf["bytes"] > 100
    txt = open(dxf_path, "r", encoding="utf-8").read()
    assert "ENTITIES" in txt and "POLYLINE" in txt
    w_in, h_in, imp_layers = import_dxf(dxf_path, dpi=96.0)
    assert w_in > 0 and h_in > 0
    assert sum(len(l.shapes) for l in imp_layers) >= 3

    # 2. EPS vector export
    eps_path = str(tmp_path / "part.eps")
    res_eps = export_eps(eps_path, 160, 120, [vl], dpi=96.0)
    assert res_eps["bytes"] > 100
    eps_txt = open(eps_path, "r", encoding="utf-8").read()
    assert eps_txt.startswith("%!PS-Adobe-3.0 EPSF-3.0")
    assert "stroke" in eps_txt

    # 3. True Vector PDF export (via QPdfWriter)
    pdf_path = str(tmp_path / "part.pdf")
    res_pdf = export_vector_pdf(pdf_path, 160, 120, [vl], dpi=300.0, background_rgba=rgba)
    assert res_pdf["bytes"] > 500
    assert open(pdf_path, "rb").read(5) == b"%PDF-"

    # 4. SVG with embedded raster + PNG opaque export
    svg_path = str(tmp_path / "combo.svg")
    export_image(rgba, svg_path, ExportOptions(format="SVG", include_raster_in_svg=True), vector_layers=[vl])
    assert "data:image/png;base64," in open(svg_path, "r", encoding="utf-8").read()

    png_opaque = str(tmp_path / "opaque.png")
    export_image(rgba, png_opaque, ExportOptions(format="PNG", png_transparent=False, bg_color=(255, 255, 255)))
    from PIL import Image
    with Image.open(png_opaque) as im:
        assert im.mode == "RGB"

    caps = format_capabilities()
    assert caps["SVG / PDF / DXF / EPS (Vector)"]["write"] is True


def test_export_workspace_ui_and_dxf_open(qtbot, tmp_path, isolated_p2_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        win.load_sample_artwork()
        win.switch_workspace("export")
        ew = win.export_workspace
        assert win.main_stack.currentWidget() is ew

        # Dynamic format-specific controls
        ew.cmb_fmt.setCurrentIndex(ew.cmb_fmt.findData("PNG"))
        assert not ew.chk_png_alpha.isHidden()
        assert ew.sl_quality.isHidden()
        assert ew._svg_box.isHidden()

        ew.cmb_fmt.setCurrentIndex(ew.cmb_fmt.findData("JPG"))
        assert not ew.sl_quality.isHidden()
        assert not ew._matte_row.isHidden()
        assert ew.chk_png_alpha.isHidden()

        ew.cmb_fmt.setCurrentIndex(ew.cmb_fmt.findData("SVG"))
        assert not ew._svg_box.isHidden()

        ew.cmb_fmt.setCurrentIndex(ew.cmb_fmt.findData("DXF"))
        ew.update_preview()
        assert "DXF" in ew.lbl_info.text()
        out_dxf = ew.export_current_document(str(tmp_path / "exported.dxf"))
        assert out_dxf and os.path.isfile(out_dxf)

        # Open the exported DXF directly back into LaserCraftWindow
        prev_tabs = win.doc_tabs.count()
        win.open_path(out_dxf)
        assert win.doc_tabs.count() == prev_tabs + 1
        assert len(win.active_controller.doc.visible_vector_layers()) >= 1
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()
