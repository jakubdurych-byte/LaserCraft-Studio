"""Tests for Document, Layers, History Undo/Redo, and native .lcproj Project Save/Load."""

from __future__ import annotations

import numpy as np
import pytest

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import AdjustmentEntry, Document, GroupLayer, Guide, RasterLayer, VectorLayer
from lasercraft.core.project import load_project, save_project
from lasercraft.vector.model import EllipseShape, RectShape, Style


def _sample_rgba(w: int = 64, h: int = 48) -> np.ndarray:
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[:, :, 0] = 200
    arr[:, :, 1] = 100
    arr[:, :, 2] = 50
    arr[:, :, 3] = 255
    return arr


def test_layers_and_undo_redo(qapp):
    doc = Document.from_image(_sample_rgba(), name="TestDoc")
    ctrl = DocumentController(doc, label="Open")
    assert len(doc.layers) == 1
    assert not ctrl.history.can_undo()

    with ctrl.edit("Add Vector Layer"):
        vl = VectorLayer(name="Shapes", shapes=[RectShape(x=5, y=5, w=20, h=20, style=Style(fill="#ff0000"))])
        doc.add_layer(vl)
    assert len(doc.layers) == 2
    assert ctrl.history.can_undo()
    assert ctrl.dirty

    # Undo & Redo
    ctrl.undo()
    assert len(doc.layers) == 1
    assert ctrl.history.can_redo()
    ctrl.redo()
    assert len(doc.layers) == 2

    # Group & Ungroup
    ids = [l.id for l in doc.layers]
    with ctrl.edit("Group"):
        grp = doc.group_layers(ids, "MyGroup")
        assert isinstance(grp, GroupLayer)
    assert len(doc.layers) == 1
    with ctrl.edit("Ungroup"):
        assert doc.ungroup(grp.id)
    assert len(doc.layers) == 2


def test_project_save_load_roundtrip(qapp, tmp_path):
    doc = Document.from_image(_sample_rgba(80, 60), name="ProjectTest")
    doc.dpi = 300.0
    doc.guides.append(Guide("h", 25.0))
    doc.selection = np.full((60, 80), 128, dtype=np.uint8)
    doc.active_raster().adjustments.append(AdjustmentEntry("basic", {"brightness": 15}))
    vl = VectorLayer(name="Vectors", shapes=[
        RectShape(x=10, y=10, w=30, h=20, rx=4, ry=4, style=Style(fill="#00ff00", stroke="#000000", stroke_width=2.0)),
        EllipseShape(cx=40, cy=30, rx=12, ry=8, style=Style(fill=None, stroke="#ff0000", stroke_width=1.0)),
    ])
    doc.add_layer(vl)

    proj_path = str(tmp_path / "design.lcproj")
    save_project(doc, proj_path)

    loaded = load_project(proj_path)
    assert loaded.width == 80 and loaded.height == 60
    assert loaded.dpi == 300.0
    assert len(loaded.guides) == 1 and loaded.guides[0].position == 25.0
    assert loaded.selection is not None and loaded.selection.shape == (60, 80)
    assert len(loaded.layers) == 2
    assert isinstance(loaded.layers[0], RasterLayer)
    assert len(loaded.layers[0].adjustments) == 1
    assert isinstance(loaded.layers[1], VectorLayer)
    assert len(loaded.layers[1].shapes) == 2

    comp = loaded.composite()
    assert comp.shape == (60, 80, 4)
